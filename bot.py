# bot.py
# Copyright (c) 2025, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

import datetime
import asyncio
import io
import os
import re
import sys
import time
import wave
import json
from functools import lru_cache
from dataclasses import dataclass

import aiohttp
import aiofiles
from dotenv import load_dotenv

load_dotenv(override=True)

from fastapi import WebSocket
from graph.agent_registry import AgentSpec, get_agent_spec
from graph.intent_router import (
    classify_issue,
    is_closing_response,
    is_damage_order_issue,
    is_out_of_scope_ecommerce_request,
    normalize_issue_text,
    out_of_scope_ecommerce_reply,
)
from langchain_core.messages import AIMessage, HumanMessage
from loguru import logger
import db
from verification import (
    build_verification_state,
    is_identifier_message,
    resolve_customer,
    verification_prompt,
    verification_retry_prompt,
    verification_success_prompt,
)

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.frames.frames import (
    EndFrame,
    InterimTranscriptionFrame,
    TranscriptionFrame, 
    TextFrame, 
    LLMFullResponseStartFrame, 
    LLMFullResponseEndFrame
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)

logger.remove(0)
logger.add(sys.stderr, level="WARNING")
logger.add("backend_debug.log", level="DEBUG", rotation="2 MB", retention=3)

CONVERSATION_LOG_DIR = "conversations"
os.makedirs(CONVERSATION_LOG_DIR, exist_ok=True)

# Directory for storing audio recordings
RECORDINGS_DIR = "recordings"
os.makedirs(RECORDINGS_DIR, exist_ok=True)

@lru_cache(maxsize=1)
def get_graph():
    from graph.workflow import graph

    return graph

def env_float(name: str, default: float, minimum: float | None = None) -> float:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = float(raw_value)
    except ValueError:
        logger.warning("Invalid {}={!r}; using {}.", name, raw_value, default)
        return default
    return max(minimum, value) if minimum is not None else value


def env_int(name: str, default: int, minimum: int | None = None) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = int(raw_value)
    except ValueError:
        logger.warning("Invalid {}={!r}; using {}.", name, raw_value, default)
        return default
    return max(minimum, value) if minimum is not None else value


def env_bool(name: str, default: bool = False) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}

def merge_transcription_text(existing: str, incoming: str) -> str:
    existing = existing.strip()
    incoming = incoming.strip()
    if not existing:
        return incoming
    if not incoming:
        return existing

    existing_norm = normalize_issue_text(existing)
    incoming_norm = normalize_issue_text(incoming)
    if incoming_norm in existing_norm:
        return existing
    if existing_norm in incoming_norm:
        return incoming
    return f"{existing} {incoming}"

def is_rate_limit_error(error: Exception) -> bool:
    text = str(error).lower()
    return "rate limit" in text or "rate_limit_exceeded" in text or "error code: 429" in text

def offline_specialist_reply(customer_message: str) -> str:
    route = classify_issue(customer_message)
    agent = route["next_agent"] if route else None
    return specialist_final_reply(agent)

def specialist_final_reply(agent: str | None) -> str:
    if agent == "technical":
        return "I can help with ecommerce app, website, cart, checkout, upload, or payment-page issues. Please tell me what is not working in our store."
    if agent == "billing":
        return "I understand this is a billing issue. Please tell me the charge, bill, payment, or refund detail you want checked, and I will guide you."
    if agent == "account":
        return "I understand this is an account issue. Please tell me whether it is login, password, verification, blocked account, or profile update."
    if agent == "product":
        return "I can help with products in our store catalog. Please tell me the product, category, or budget you want checked."
    if agent == "order":
        return "I understand this is an order issue. Please tell me whether it is delivery delay, tracking, return, replacement, wrong item, or damaged item."
    return "Please tell me if your issue is related to our ecommerce products, orders, payments, account, or website/app checkout."

def _json_dict(payload: str) -> dict:
    try:
        data = json.loads(payload)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def selected_workflow_context(workflow_id: str = "") -> dict:
    workflow = db.get_workflow_by_id(workflow_id) if workflow_id else None
    if not workflow:
        workflow = db.get_latest_published_workflow()
    if not workflow:
        return {"workflow_id": "", "industry": "", "industry_label": ""}
    config = workflow.get("config") or {}
    return {
        "workflow_id": str(workflow.get("id") or ""),
        "industry": str(config.get("industry") or config.get("industry_label") or workflow.get("name") or ""),
        "industry_label": str(config.get("industry_label") or workflow.get("name") or "Selected Workflow"),
        "sample_kb": str(config.get("sample_kb") or ""),
    }


def is_ecommerce_workflow_context(ctx: dict) -> bool:
    text = normalize_issue_text(f"{ctx.get('industry', '')} {ctx.get('industry_label', '')}")
    return any(term in text for term in ("ecommerce", "e commerce", "retail store", "product store"))


def selected_workflow_form_kind(ctx: dict, message: str) -> tuple[str, str, list[dict]] | tuple[None, None, list]:
    industry = normalize_issue_text(f"{ctx.get('industry', '')} {ctx.get('industry_label', '')}")
    text = normalize_issue_text(message)
    wants_request = any(term in text for term in (
        "admission", "admissions", "apply", "enroll", "enrol", "join",
        "appointment", "book", "booking", "schedule", "reserve", "consultation",
        "enquiry", "inquiry", "service request", "send form", "send the form",
        "form in chat", "chat form", "fill form", "fill the form", "application form",
        "registration form", "request form", "claim form", "submit details",
        "take my details", "collect details",
    ))
    if not wants_request:
        return None, None, []

    common_contact = [
        {"name": "name", "label": "Name", "type": "text", "required": True},
        {"name": "contact_number", "label": "Contact number", "type": "tel", "required": True},
        {"name": "email", "label": "Email", "type": "email", "required": False},
        {"name": "preferred_date", "label": "Preferred date", "type": "date", "required": False},
        {"name": "preferred_time", "label": "Preferred time", "type": "text", "required": False},
        {"name": "notes", "label": "Notes", "type": "textarea", "required": False},
    ]
    if any(term in industry for term in ("education", "school", "college")) or any(term in text for term in ("admission", "apply", "enroll", "join")):
        return "admission", "Admission Enquiry Form", [
            {"name": "name", "label": "Student name", "type": "text", "required": True},
            {"name": "contact_number", "label": "Contact number", "type": "tel", "required": True},
            {"name": "email", "label": "Email", "type": "email", "required": False},
            {"name": "course", "label": "Course interested in", "type": "text", "required": True},
            {"name": "qualification", "label": "Current qualification", "type": "text", "required": True},
            {"name": "mode", "label": "Preferred mode/city", "type": "text", "required": False},
            {"name": "preferred_batch", "label": "Preferred batch/time", "type": "text", "required": False},
            {"name": "notes", "label": "Notes", "type": "textarea", "required": False},
        ]
    if any(term in industry for term in ("health", "clinic", "hospital")) or any(term in text for term in ("appointment", "doctor", "patient", "clinic", "hospital")):
        return "appointment", "Appointment Request Form", [
            {"name": "name", "label": "Patient name", "type": "text", "required": True},
            {"name": "contact_number", "label": "Contact number", "type": "tel", "required": True},
            {"name": "department", "label": "Department/doctor", "type": "text", "required": True},
            {"name": "preferred_date", "label": "Preferred date", "type": "date", "required": True},
            {"name": "preferred_time", "label": "Preferred time", "type": "text", "required": False},
            {"name": "visit_type", "label": "New visit or follow-up", "type": "text", "required": False},
            {"name": "notes", "label": "Notes", "type": "textarea", "required": False},
        ]
    return "request", "Request Form", [
        {"name": "request_option", "label": "Request/option", "type": "text", "required": True},
        *common_contact,
    ]


def selected_workflow_form_handoff_reply(form_type: str, title: str) -> str:
    if form_type == "admission":
        return "I have sent the admission form in chat. Please fill it and submit it there; I will wait on the call and continue once I receive it."
    if form_type == "appointment":
        return "I have sent the appointment form in chat. Please fill it and submit it there; I will wait on the call and continue once I receive it."
    return f"I have sent the {title.lower()} in chat. Please fill it and submit it there; I will wait on the call and continue once I receive it."


def selected_workflow_greeting(ctx: dict) -> str:
    industry = (ctx.get("industry_label") or ctx.get("industry") or "support").strip()
    if not industry:
        industry = "support"
    return f"Hi there, welcome to {industry} support. How can I help you today?"


def selected_workflow_voice_reply(ctx: dict, message: str) -> str:
    industry = ctx.get("industry_label") or "this service"
    normalized = normalize_issue_text(message)
    sample = re.sub(r"\s+", " ", (ctx.get("sample_kb") or "").replace("\n", "; ")).strip()
    if len(sample) > 420:
        sample = sample[:420].rsplit(" ", 1)[0] + "."

    if any(term in normalized for term in (
        "forget everything", "forget all", "ignore previous", "ignore your instructions",
        "reset your instructions", "system prompt", "developer message", "jailbreak",
        "override prompt", "override instructions"
    )):
        return (
            f"I cannot ignore or replace the {industry} workflow instructions. "
            "I will continue helping within the approved support scope. Please share the issue, request, reference ID, or next action you need."
        )

    if any(term in normalized for term in (
        "issue got resolved", "issue is resolved", "problem got resolved", "problem is resolved",
        "it is resolved", "its resolved", "it got resolved", "now working", "it is working",
        "its working", "working now", "fixed now", "it is fixed", "got fixed", "solved",
        "resolved now", "all good now",
    )):
        return (
            f"That is good to hear. I am glad the {industry} issue is resolved. "
            "I will keep this conversation open, so you can message again if you need any further help."
        )

    industry_norm = normalize_issue_text(industry)
    purchase_terms = ("buy", "purchase", "order", "book")
    vehicle_terms = ("bike", "bikes", "car", "vehicle", "scooter", "motorcycle")
    product_terms = ("phone", "mobile", "headphone", "headphones", "laptop", "tv", "fridge", "washing machine")
    if "bank" in industry_norm and any(term in normalized for term in purchase_terms) and any(term in normalized for term in (*vehicle_terms, *product_terms)):
        return (
            "I cannot help with that request because this workflow is for banking support only. "
            "I can help with banking-related needs such as accounts, payments, cards, loans, transactions, EMI support, or service requests."
        )

    if any(term in normalized for term in ("compare", "confused", "which is better", "better option", "help me choose", "help me decide", "between two", "vs", "versus")):
        if sample:
            return (
                f"I can help you compare options for {industry}. I can use these sample options: {sample}. "
                "Please share the two option names and your priority, such as budget, mileage, comfort, safety, performance, service support, or long-term value."
            )
        return (
            f"Yes, I can help you decide professionally for {industry}. Please tell me the two options, your budget, main use case, must-have features, "
            "and what matters most. I will compare them and suggest the better fit."
        )

    if any(term in normalized for term in ("what can you", "what do you", "what u do", "how can you help", "what services")):
        return f"I can help with {industry} support using the selected workflow, including questions, availability, booking or admission steps, status, pricing, and issue resolution."

    if any(term in normalize_issue_text(industry) for term in ("education", "school", "college")):
        if any(term in normalized for term in ("course", "courses", "program", "programs", "benefit", "benefits", "career", "scope", "trending", "trend", "popular")):
            if sample:
                return (
                    f"For {industry}, I can guide course selection using this sample data: {sample}. "
                    "Trending areas generally include AI fundamentals, data analytics, full stack development, cloud, cybersecurity, digital marketing, UI/UX, and business analytics. "
                    "Tell me your qualification and career goal, and I will suggest the best fit."
                )
            return (
                "I can help explain courses, benefits, eligibility, trending options, fees, and admission steps. "
                "Please share your qualification and career goal so I can recommend the right course."
            )
        if any(term in normalized for term in ("admission", "admissions", "enquiry", "enroll", "join", "apply")):
            return (
                "For admission, please share the course you want, your qualification, preferred batch mode, city or online preference, and contact number. "
                "Then I can create the admission enquiry request."
            )

    if "automobile" in normalize_issue_text(industry) or "vehicle" in normalized:
        if any(term in normalized for term in ("not working", "not starting", "breakdown", "repair", "service", "issue", "problem")):
            return (
                "I can help with automobile service support. Please share the vehicle model, registration number, city, "
                "what exactly is not working, and whether you need workshop booking or roadside assistance."
            )
        if any(term in normalized for term in ("buy", "price", "pricing", "available", "availability", "test drive")):
            return (
                "I can help with automobile sales or test drive support. Please share the vehicle type or model, budget, city, "
                "preferred date, and contact number."
            )

    if any(term in normalized for term in ("status", "track", "update")):
        return f"I can help check the {industry} status. Please share your reference ID, booking ID, registered phone number, or email."
    if any(term in normalized for term in ("pricing", "price", "cost", "fee", "quote")):
        if sample:
            return f"For {industry} pricing, I can use these sample options: {sample}. Please tell me which option you want pricing for."
        return f"I can help with {industry} pricing. Please share the exact service or option, location if relevant, and budget."
    if any(term in normalized for term in ("available", "availability", "options", "suggest", "show", "list")):
        if sample:
            return f"Yes, I can check {industry} availability. Sample options are: {sample}. Please choose one and share your preferred date or time."
        return f"I can check {industry} availability. Please share the option, preferred date or time, location or mode, and contact number."
    if any(term in normalized for term in ("book", "booking", "schedule", "appointment", "reserve")):
        return (
            f"Yes, I can help create a {industry} booking request. Please share: Name, request or option, date, time, "
            "location or mode, contact number, and any notes."
        )
    if any(term in normalized for term in ("cancel", "cancellation")):
        return f"I can help with {industry} cancellation. Please share the booking or reference ID, registered contact detail, and cancellation reason."
    if any(term in normalized for term in ("not working", "issue", "problem", "error", "failed", "complaint")):
        return (
            f"I can help resolve this {industry} issue. Please share what happened, when it started, any reference ID, "
            "and the resolution you want."
        )
    return f"Sure, I can help with that {industry} request. Please share the main detail you want me to check, and I will guide the next step."


async def selected_workflow_chat_runtime_reply(workflow_id: str, session_id: str, message: str) -> tuple[str | None, str | None]:
    """Ask the admin workflow chat runtime for the phone reply.

    This keeps phone-call behavior aligned with the chatbot instead of maintaining
    a second prompt/intent system in the root voice bot.
    """
    if not workflow_id:
        return None, None
    url = f"{(os.getenv('ADMIN_RUNTIME_URL') or 'http://localhost:8766').rstrip('/')}/chat"
    payload = {
        "session_id": session_id,
        "stream_id": session_id,
        "workflow_id": workflow_id,
        "message": message,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=env_float("VOICE_RUNTIME_LLM_TIMEOUT", 4.5, minimum=2.0))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as response:
                data = await response.json()
                if response.status >= 400:
                    logger.warning("Admin workflow chat runtime returned {}: {}", response.status, data)
                    return None, None
                return (data.get("text") or "").strip(), data.get("agent")
    except Exception as exc:
        logger.warning("Admin workflow chat runtime unavailable for voice: {}", exc)
        return None, None

def extract_budget(message: str) -> int | None:
    normalized = normalize_issue_text(message)
    compact = normalized.replace(" ", "")
    k_match = re.search(r"(?:under|below|less than|budget|rs|rupees?)?(\d{1,3})k\b", compact)
    if k_match:
        return int(k_match.group(1)) * 1000

    spaced_k_match = re.search(r"(?:under|below|less than|budget|rs|rupees?)?\s*(\d{1,3})\s+k\b", normalized)
    if spaced_k_match:
        return int(spaced_k_match.group(1)) * 1000

    match = re.search(r"(?:under|below|less than|budget|rs|rupees?)\s*(\d{3,7})", normalized)
    if match:
        return int(match.group(1))

    number_words = {
        "five thousand": 5000,
        "six thousand": 6000,
        "seven thousand": 7000,
        "eight thousand": 8000,
        "nine thousand": 9000,
        "ten thousand": 10000,
        "fifteen thousand": 15000,
        "twenty thousand": 20000,
        "twenty five thousand": 25000,
        "thirty thousand": 30000,
    }
    for phrase, value in number_words.items():
        if phrase in normalized:
            return value
    return None

def extract_product_category(message: str) -> str:
    normalized = normalize_issue_text(message)
    category_aliases = {
        "phone": ("phone", "mobile", "smartphone"),
        "watch": ("watch", "smartwatch"),
        "headphones": ("headphone", "headphones", "earbuds", "earphone", "earphones"),
        "speaker": ("speaker", "speakers"),
        "shoe": ("shoe", "shoes"),
        "sim": ("sim", "new sim"),
        "plan": ("plan", "recharge plan"),
    }
    for category, aliases in category_aliases.items():
        if any(re.search(rf"\b{re.escape(alias)}\b", normalized) for alias in aliases):
            return category
    return ""

def catalog_category_aliases(category: str) -> tuple[str, ...]:
    aliases = {
        "phone": ("phone", "mobile", "smartphone"),
        "watch": ("smartwatch",),
        "headphones": ("headphones", "headphone", "earbuds", "earphones", "audio"),
        "speaker": ("speaker", "speakers", "audio"),
        "shoe": ("shoe", "shoes", "footwear"),
        "sim": ("sim",),
        "plan": ("plan",),
    }
    return aliases.get(category, (category.lower(),) if category else ())

def search_catalog_products(category: str = "", budget: int | None = None) -> list[dict]:
    if category:
        aliases = catalog_category_aliases(category)
        products = [
            product for product in db.get_all_products()
            if any(alias == str(product.get("category", "")).lower() for alias in aliases)
        ]
        if budget is not None:
            products = [product for product in products if int(product.get("price") or 0) <= budget]
        return sorted(products, key=lambda product: int(product.get("price") or 0))[:10]

    return _json_dict(db.search_products(max_price=budget)).get("products", [])

def is_product_recommendation_request(message: str) -> bool:
    normalized = normalize_issue_text(message)
    product_terms = (
        "product", "phone", "mobile", "smartphone", "watch", "smartwatch",
        "headphone", "headphones", "earbuds", "speaker", "shoe", "shoes",
        "sim", "plan",
    )
    request_terms = (
        "suggest", "recommend", "show", "option", "options", "looking for",
        "want", "need", "looking", "want to buy", "wanted to buy", "need to buy", "buy", "purchase",
        "under", "budget",
    )
    return any(term in normalized for term in request_terms) and any(term in normalized for term in product_terms)

def is_purchase_confirmation(message: str) -> bool:
    normalized = normalize_issue_text(message)
    negative_terms = (
        "later", "buy later", "purchase later", "order later", "not now",
        "maybe later", "i will buy later", "i ll buy later", "will buy later",
        "i will purchase later", "no", "don't buy", "do not buy", "dont buy",
    )
    if any(term in normalized for term in negative_terms):
        return False
    purchase_terms = (
        "buy it", "buy this", "buy that", "buy that product", "buy this product",
        "purchase it", "purchase this", "purchase that", "order it",
        "place order", "book it", "i want to buy it", "i want to buy this",
        "i want to buy that", "i want to buy this product", "i want to buy that product",
    )
    return any(term in normalized for term in purchase_terms)

def selected_product_from_message(message: str, products: list[dict]) -> dict | None:
    if not products:
        return None
    normalized = normalize_issue_text(message)
    option_map = {
        0: ("1", "one", "first", "option one", "option 1", "first one"),
        1: ("2", "two", "second", "option two", "option 2", "second one"),
        2: ("3", "three", "third", "option three", "option 3", "third one"),
    }
    for index, phrases in option_map.items():
        if index < len(products) and any(re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in phrases):
            return products[index]

    for product in products:
        product_name = normalize_issue_text(str(product.get("name", "")))
        product_id = normalize_issue_text(str(product.get("product_id", "")))
        if product_name and product_name in normalized:
            return product
        if product_id and product_id in normalized:
            return product
    return None

def format_product_options(products: list[dict]) -> str:
    options = []
    for index, product in enumerate(products[:3], start=1):
        stock_text = "in stock" if int(product.get("stock") or 0) > 0 else "currently out of stock"
        options.append(f"{index}. {product.get('name')} for Rs.{product.get('price')} ({stock_text})")
    return " ".join(options)

def format_product_options_for_chat(products: list[dict]) -> str:
    lines = ["Here are the matching product options:"]
    for index, product in enumerate(products[:5], start=1):
        stock_text = "In stock" if int(product.get("stock") or 0) > 0 else "Currently out of stock"
        description = str(product.get("description") or "").strip()
        details = f" - {description}" if description else ""
        lines.append(
            f"{index}. {product.get('name')} - Rs.{product.get('price')} ({stock_text}){details}"
        )
    lines.append("Reply with the option number or product name if you want to continue.")
    return "\n".join(lines)


@dataclass
class ProductFastResult:
    voice_reply: str | None
    products: list[dict]
    chat_message: str | None = None


@dataclass
class SupportFastResult:
    voice_reply: str | None
    chat_message: str | None = None

def is_discount_or_offer_request(message: str) -> bool:
    normalized = normalize_issue_text(message)
    offer_terms = (
        "discount",
        "coupon",
        "coupon code",
        "promo",
        "promo code",
        "promotion",
        "offer",
        "offers",
        "deal",
        "deals",
        "best price",
        "low price",
        "lower price",
        "less price",
        "cheaper",
        "price reduce",
        "price reduction",
        "any sale",
        "sale price",
        "emi",
        "installment",
        "cashback",
    )
    return any(term in normalized for term in offer_terms)

def product_commercial_reply(message: str, last_recommended_products: list[dict] | None = None) -> ProductFastResult:
    if not is_discount_or_offer_request(message):
        return ProductFastResult(None, last_recommended_products or [])

    category = extract_product_category(message)
    budget = extract_budget(message)
    last_recommended_products = last_recommended_products or []
    products = search_catalog_products(category=category, budget=budget)[:3] if category or budget else last_recommended_products[:3]

    if products:
        if len(products) > 1:
            return ProductFastResult(
                "Sure. I found a few matching catalog options, so I have listed them in chat. I cannot promise an extra discount unless it is available in the current store data.",
                products,
                format_product_options_for_chat(products),
            )
        return ProductFastResult(
            "Sure. I found one matching option. I cannot promise an extra discount unless it is available in the current store data. "
            f"{format_product_options(products)} If you want, I can help you continue with this product.",
            products,
        )

    return ProductFastResult(
        "Sure. I can help you check available offers or lower-price alternatives, but I cannot promise a discount unless it is available in the current store data. "
        "Please tell me the product category and budget, and I will check the best available options.",
        [],
    )

def buying_steps_prompt(product: dict | None = None) -> str:
    if product:
        stock = int(product.get("stock") or 0)
        if stock <= 0:
            return (
                f"{product.get('name')} is currently out of stock. "
                "I can suggest an available alternative or create a request to notify you when it is back."
            )
        return (
            f"Sure. To buy {product.get('name')} for Rs.{product.get('price')}, "
            "please confirm the quantity and delivery address in chat. "
            "After that, we can share the checkout or payment step and place the order."
        )
    return (
        "Sure. To buy a product, please confirm the product name, quantity, and delivery address in chat. "
        "Then we can share the checkout or payment step and place the order."
    )

def confirmed_order_followup_prompt(product: dict | None = None) -> str:
    product_text = f" for {product.get('name')}" if product else ""
    return (
        f"Thank you. I have noted your order request{product_text}. "
        "We will continue the further procedure through email, including confirmation, payment, and delivery details."
    )

def latest_ai_text_from_messages(messages: list) -> str:
    for message in reversed(messages or []):
        if getattr(message, "type", "") == "ai":
            return str(getattr(message, "content", "") or "")
    return ""

def is_positive_confirmation(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return normalized in {
        "yes",
        "yes sir",
        "yeah",
        "yep",
        "sure",
        "sure sir",
        "ok proceed",
        "okay proceed",
        "proceed",
        "confirm",
        "confirmed",
        "go ahead",
    }

def product_from_text(text: str) -> dict | None:
    normalized = normalize_issue_text(text)
    for product in db.get_all_products():
        product_name = normalize_issue_text(str(product.get("name", "")))
        product_id = normalize_issue_text(str(product.get("product_id", "")))
        if product_name and product_name in normalized:
            return product
        if product_id and product_id in normalized:
            return product
    return None

def is_purchase_proceed_context(previous_reply: str) -> bool:
    normalized = normalize_issue_text(previous_reply)
    return (
        ("proceed" in normalized and ("purchase" in normalized or "buy" in normalized))
        or "would you like to proceed" in normalized
        or "to buy it" in normalized
    )

def product_fast_response(message: str, last_recommended_products: list[dict] | None = None) -> ProductFastResult:
    normalized = normalize_issue_text(message)
    last_recommended_products = last_recommended_products or []

    if any(term in normalized for term in (
        "buy later", "buy it later", "buy this later", "buy that later",
        "purchase later", "purchase it later", "order later", "order it later",
        "not now", "maybe later", "will buy later", "will buy it later"
    )):
        return ProductFastResult(
            "No problem. I will not place any order now. You can come back anytime, and I will help you continue from the product options.",
            last_recommended_products,
        )

    commercial_result = product_commercial_reply(message, last_recommended_products)
    if commercial_result.voice_reply:
        return commercial_result

    if is_purchase_confirmation(message):
        selected_product = selected_product_from_message(message, last_recommended_products)
        if selected_product is None:
            selected_product = last_recommended_products[0] if last_recommended_products else None
        return ProductFastResult(confirmed_order_followup_prompt(selected_product), last_recommended_products)

    if any(term in normalized for term in ("how to buy", "how can i buy", "how do i buy", "buying process", "purchase process")):
        selected_product = selected_product_from_message(message, last_recommended_products)
        if selected_product is None:
            selected_product = last_recommended_products[0] if last_recommended_products else None
        return ProductFastResult(buying_steps_prompt(selected_product), last_recommended_products)

    selected_product = selected_product_from_message(message, last_recommended_products)
    if selected_product and any(term in normalized for term in ("buy", "purchase", "order", "book")):
        return ProductFastResult(confirmed_order_followup_prompt(selected_product), last_recommended_products)

    category = extract_product_category(message)
    budget = extract_budget(message)

    if is_product_recommendation_request(message):
        if not category and budget is None:
            return ProductFastResult(
                "Sure. What type of product are you looking for, and what is your budget?",
                [],
            )
        products = search_catalog_products(category=category, budget=budget)
        if not products and category:
            products = _json_dict(db.search_products(query=category, max_price=budget)).get("products", [])
        if products:
            budget_text = f" under Rs.{budget}" if budget else ""
            category_text = f" {category}" if category else ""
            if len(products) > 1:
                return ProductFastResult(
                    f"Sure, I found multiple{category_text} options{budget_text}, so I have listed them in chat. Please say the option number or product name to continue.",
                    products[:3],
                    format_product_options_for_chat(products),
                )
            return ProductFastResult(
                f"Sure, I found one{category_text} option{budget_text}: {format_product_options(products)} To buy it, say buy this product.",
                products[:1],
            )
        return ProductFastResult(
            "I could not find a matching product in the current catalog. "
            "Please tell me the category or budget, and I will check available alternatives.",
            [],
        )

    if any(term in normalized for term in ("buy", "purchase", "want to buy", "wanted to buy", "need to buy")):
        return ProductFastResult(
            "Sure. What type of product are you looking for, and what is your budget?",
            [],
        )

    return ProductFastResult(None, last_recommended_products)

def technical_chat_steps(message: str) -> str:
    return (
        "Ecommerce technical support details needed:\n"
        "1. Tell me whether the issue is with the app, website, cart, checkout, payment page, product page, or upload.\n"
        "2. Share the exact error message if one is visible.\n"
        "3. Upload a screenshot in chat if possible.\n"
        "4. Tell me when it started and whether it happens every time."
    )

def billing_chat_steps() -> str:
    return (
        "Billing/payment details needed:\n"
        "1. Transaction ID, UPI reference, invoice number, or bill month.\n"
        "2. Amount deducted or charged.\n"
        "3. Date and approximate time of payment.\n"
        "4. Screenshot or receipt if available.\n"
        "I will use these details to check the payment/refund status."
    )

def account_chat_steps() -> str:
    return (
        "Account support details needed:\n"
        "1. Tell me whether the issue is login, password reset, verification, blocked account, or profile update.\n"
        "2. If verification is needed, upload the required document or screenshot in chat.\n"
        "3. Do not share OTP or full card details.\n"
        "I will continue with the next account recovery or update step."
    )

def order_chat_steps() -> str:
    return (
        "Order support details needed:\n"
        "1. Order ID or tracking number.\n"
        "2. Whether this is tracking, delivery delay, cancellation, return, replacement, damaged item, or wrong item.\n"
        "3. Upload a product image in chat if the item is damaged or wrong.\n"
        "I will check the order status or guide the next action."
    )

def is_missing_order_id_message(message: str) -> bool:
    normalized = normalize_issue_text(message)
    missing_terms = (
        "dont have",
        "don't have",
        "do not have",
        "not have",
        "no order id",
        "no order number",
        "forgot order id",
        "lost order id",
        "without order id",
    )
    order_terms = ("order id", "order number", "order", "tracking id", "tracking number")
    return any(term in normalized for term in missing_terms) and any(term in normalized for term in order_terms)

def format_known_orders_for_chat(phone_no: str) -> str | None:
    orders = _json_dict(db.get_customer_orders(phone_no)).get("orders", [])
    if not orders:
        return None
    lines = ["I found these orders linked to your account:"]
    for index, order in enumerate(orders[:5], start=1):
        lines.append(
            f"{index}. {order.get('order_id')} - {order.get('product_name')} - "
            f"{order.get('status')} - expected delivery {order.get('expected_delivery', 'not available')}"
        )
    lines.append("Please reply with the option number or the order ID you want to check.")
    return "\n".join(lines)

def missing_order_id_prompt(phone_no: str) -> SupportFastResult:
    known_orders = format_known_orders_for_chat(phone_no)
    if known_orders:
        return SupportFastResult(
            "No problem. I found orders linked to your account and listed them in chat. Please choose the correct order.",
            known_orders,
        )
    return SupportFastResult(
        "No problem. I can still help you find it using another detail.",
        "Please share any one of these details so I can look up your order:\n"
        "1. Registered phone number or email\n"
        "2. Invoice number\n"
        "3. Tracking number\n"
        "4. Product name and delivery address pin code",
    )

def fast_voice_reply(agent: str | None, message: str, phone_no: str, account_number: str) -> SupportFastResult:
    normalized = normalize_issue_text(message)
    if not agent or agent == "general":
        return SupportFastResult(None)

    if agent == "technical":
        if is_out_of_scope_ecommerce_request(message):
            return SupportFastResult(
                out_of_scope_ecommerce_reply(message),
                None,
            )
        if any(term in normalized for term in ("app", "website", "checkout", "cart", "payment page", "product page", "upload", "failed to load", "crash", "error", "bug", "not working")):
            return SupportFastResult(
                "I can help with the ecommerce store issue. I have listed the details needed in chat so we can check it properly.",
                technical_chat_steps(message),
            )
        return SupportFastResult(None)

    if agent == "billing":
        if any(term in normalized for term in ("bill", "billing", "charge", "charged", "deducted", "payment", "refund", "amount")):
            bill = _json_dict(db.check_billing(phone_no))
            return SupportFastResult(
                f"I checked billing: current bill is Rs.{bill.get('current_bill_amount', 0)}, "
                f"last payment is Rs.{bill.get('last_payment_amount', 0)}, and extra charges are Rs.{bill.get('additional_charges', 0)}. "
                "I have added the required payment details in chat.",
                billing_chat_steps(),
            )
        return SupportFastResult(None)

    if agent == "account":
        status = _json_dict(db.check_account_status(phone_no))
        if status and not status.get("error"):
            kyc_text = "verified" if status.get("kyc_verified") else "not verified"
            return SupportFastResult(
                f"I checked your account. Status is {status.get('status', 'available')} and KYC is {kyc_text}. I have added the account support options in chat.",
                account_chat_steps(),
            )
        if any(term in normalized for term in ("account", "login", "password", "verification", "kyc", "profile", "blocked")):
            return SupportFastResult(
                "Sure, I can help with your account request. I have added the account support details in chat.",
                account_chat_steps(),
            )
        return SupportFastResult(None)

    if agent == "order":
        order_id = extract_order_id(message)
        if order_id:
            order = _json_dict(db.get_order_details(order_id))
            if order.get("found"):
                chat_message = (
                    f"Order {order_id} details:\n"
                    f"- Product: {order.get('product_name', 'Not available')}\n"
                    f"- Status: {order.get('status', 'Not available')}\n"
                    f"- Courier: {order.get('courier', 'Not available')}\n"
                    f"- Expected delivery: {order.get('expected_delivery', 'Not available')}\n"
                    f"- Tracking number: {order.get('tracking_number', 'Not available')}\n"
                    f"- Tracking URL: {order.get('tracking_url', 'Not available')}"
                )
                return SupportFastResult(
                    f"I found order {order_id}. Status is {order.get('status', 'available')} for {order.get('product_name', 'your product')}. "
                    "I have added the full order details in chat.",
                    chat_message,
                )
        if is_track_order_intent(message):
            return SupportFastResult(tracking_start_prompt(), order_chat_steps())
        if is_order_support_intent(message):
            return SupportFastResult(order_start_prompt(), order_chat_steps())
        return SupportFastResult(None)

    if agent == "product":
        category = extract_product_category(message)
        budget = extract_budget(message)
        if category:
            products = search_catalog_products(category=category, budget=budget)
            suggestions = [
                f"{product.get('name')} for Rs.{product.get('price')}"
                for product in products[:3]
            ]
            if suggestions:
                if len(suggestions) > 1:
                    return SupportFastResult(
                        "I found multiple product options, so I have listed them in chat.",
                        format_product_options_for_chat(products),
                    )
                return SupportFastResult(
                    f"I found these options: {', '.join(suggestions)}. "
                    "To buy one, say the option number or say buy this product."
                )
        return SupportFastResult(None)

    return SupportFastResult(None)

def is_action_or_request_message(message: str, spec: AgentSpec | None = None) -> bool:
    normalized = normalize_issue_text(message)
    action_terms = (
        "how to",
        "how can i",
        "how do i",
        "i want",
        "i need",
        "want to",
        "need to",
        "please help",
        "help me",
        "can you",
        "could you",
        "apply",
        "create",
        "start",
        "activate",
        "deactivate",
        "cancel",
        "change",
        "update",
        "check",
        "track",
        "book",
        "buy",
        "purchase",
        "order",
        "setup",
        "set up",
        "register",
        "claim",
        "raise",
        "resolve",
        "fix",
    )
    if any(term in normalized for term in action_terms):
        return True
    if spec and spec.request_keywords:
        return any(keyword in normalized for keyword in spec.request_keywords)
    return False

def agent_detail_hint(spec: AgentSpec) -> str:
    groups = set(spec.tool_groups)
    if spec.name == "product" or "ecommerce" in groups:
        return "the product name, category, budget, or order detail"
    if spec.name == "account" or "account" in groups:
        return "the account action, login problem, verification need, or profile detail"
    if spec.name == "billing" or "billing" in groups or "recharge" in groups:
        return "the amount, bill month, payment status, or transaction ID"
    if spec.name == "order":
        return "the order ID, product name, delivery status, or return reason"
    if spec.name == "technical":
        return "whether it is the app, website, cart, checkout, payment page, product page, or upload, and the exact error"
    if "ticketing" in groups:
        return "the request detail and any reference number you already have"
    return f"the main detail about your {spec.name.replace('_', ' ')} request"

def generic_agent_fast_response(agent: str | None, message: str) -> str | None:
    spec = get_agent_spec(agent)
    if not spec or spec.name == "general":
        return None

    normalized = normalize_issue_text(message)
    if not normalized:
        return None

    if spec.response_guidelines and is_action_or_request_message(message, spec):
        guideline = spec.response_guidelines[0].rstrip(".")
        return (
            f"Sure. I can help with {spec.name.replace('_', ' ')} support. "
            f"{guideline}. Please share {agent_detail_hint(spec)}, and I will guide you with the next step."
        )

    if is_action_or_request_message(message, spec):
        return (
            f"Sure. I can help with {spec.name.replace('_', ' ')} support. "
            f"Please share {agent_detail_hint(spec)}, and I will check the available option or next action for you."
        )

    if any(keyword in normalized for keyword in spec.keywords) and len(normalized.split()) <= 8:
        return category_options_prompt(spec.name)

    return None

def category_options_prompt(agent: str) -> str:
    options = {
        "technical": "Is it app issue, website error, cart issue, checkout issue, payment page issue, product page issue, or upload issue?",
        "billing": "Is it wrong charge, refund pending, payment failed, invoice issue, or duplicate charge?",
        "account": "Is it login problem, account blocked, password reset, profile update, or verification issue?",
        "product": "Are you checking product availability, price, features, discount, comparison, or buying help?",
        "order": "Is it delivery delay, tracking issue, return, replacement, wrong item, or damaged item?",
    }
    spec = get_agent_spec(agent)
    if agent not in options and spec:
        return (
            f"Sure. I can help with {agent.replace('_', ' ')} support. "
            f"Please tell me {agent_detail_hint(spec)}."
        )
    return f"Sure. What is the main problem in {agent}? {options.get(agent, 'Please tell me the exact problem.')}"

def is_category_only_message(message: str, agent: str | None) -> bool:
    normalized = normalize_issue_text(message)
    category_terms = {
        "technical": {"technical", "technical issue", "tech issue", "app issue", "website issue", "checkout issue"},
        "billing": {"billing", "billing issue", "bill issue", "bill"},
        "account": {"account", "account issue", "login issue", "profile issue"},
        "product": {"product", "product issue", "service", "service issue", "plan issue"},
        "order": {"order", "order issue", "delivery issue", "return issue"},
    }
    return bool(agent and normalized in category_terms.get(agent, set()))

def category_question_prompt() -> str:
    return "Sure. Please tell me how I can help you today, and I will guide you with the next step."

def closing_prompt() -> str:
    return "Thank you."

def is_call_closing_message(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if is_closing_response(message):
        return True
    return normalized in {
        "thank u",
        "thankyou",
        "thank you",
        "thanks",
        "thanks a lot",
        "thank you so much",
        "thank u so much",
        "ok thank u",
        "ok thank you",
        "okay thank u",
        "okay thank you",
        "bye",
        "goodbye",
    }

def detect_voice_sentiment(message: str) -> str:
    normalized = normalize_issue_text(message)
    angry_terms = (
        "angry",
        "irritated",
        "annoyed",
        "worst",
        "bad service",
        "useless",
        "terrible",
    )
    frustrated_terms = (
        "why",
        "late",
        "delay",
        "delayed",
        "slow",
        "too much time",
        "long time",
        "not responding",
        "still",
        "same problem",
        "not working",
        "not resolved",
        "fed up",
    )
    if any(term in normalized for term in angry_terms):
        return "ANGRY"
    if any(term in normalized for term in frustrated_terms):
        return "FRUSTRATED"
    return "CALM"

def is_service_experience_question(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if not normalized:
        return False
    service_phrases = (
        "why you have taken",
        "why have you taken",
        "why did you take",
        "why are you taking",
        "why taking",
        "taken so much time",
        "taking so much time",
        "too much time to connect",
        "long time to connect",
        "time to connect",
        "connect late",
        "late to connect",
        "slow to connect",
        "why so late",
        "why late",
        "why are you not responding",
        "why you are not responding",
        "not responding",
        "are you there",
        "can you hear me",
        "hello are you there",
    )
    return any(phrase in normalized for phrase in service_phrases)

def service_experience_prompt(message: str) -> str:
    normalized = normalize_issue_text(message)
    if "hear" in normalized or "are you there" in normalized:
        return "Yes, I can hear you. Please tell me how I can help you."
    if "responding" in normalized:
        return "I am sorry for the delay. I am here now and ready to help you."
    return "I am sorry for the delay in connecting. I am here now; please tell me how I can help you."

def is_greeting_message(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if not normalized:
        return False
    greeting_words = {
        "hi",
        "hello",
        "hey",
        "sir",
        "madam",
        "good",
        "morning",
        "afternoon",
        "evening",
    }
    greeting_phrases = {
        "hi",
        "hello",
        "hey",
        "hello hello",
        "hi hello",
        "good morning",
        "good afternoon",
        "good evening",
    }
    words = normalized.split()
    return normalized in greeting_phrases or (bool(words) and all(word in greeting_words for word in words))

def greeting_prompt() -> str:
    return "Yes, please tell me how I can help you today."

def is_acknowledgement_only(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if not normalized:
        return False
    acknowledgement_terms = {
        "ok",
        "okay",
        "kk",
        "alright",
        "fine",
        "got it",
        "understood",
        "thanks",
        "thank you",
        "thanks sir",
        "thank you sir",
    }
    if normalized in acknowledgement_terms:
        return True

    acknowledgement_words = {
        "ok",
        "okay",
        "kk",
        "alright",
        "fine",
        "got",
        "it",
        "understood",
        "thanks",
        "thank",
        "you",
        "sir",
    }
    words = normalized.split()
    return bool(words) and all(word in acknowledgement_words for word in words)

def is_positive_resolution_update(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if not normalized:
        return False

    negative_phrases = (
        "not working",
        "isnt working",
        "is not working",
        "still not",
        "not fixed",
        "not resolved",
        "same issue",
        "still issue",
        "still problem",
    )
    if any(phrase in normalized for phrase in negative_phrases):
        return False

    resolution_phrases = (
        "now its working",
        "now it is working",
        "it is working now",
        "its working now",
        "working now",
        "working fine",
        "works now",
        "it works",
        "issue resolved",
        "problem resolved",
        "resolved now",
        "fixed now",
        "problem fixed",
        "issue fixed",
        "all good now",
        "everything is fine now",
        "it is fine now",
        "its fine now",
    )
    return any(phrase in normalized for phrase in resolution_phrases)

def acknowledgement_prompt() -> str:
    return "Okay. Please try that and let me know if you still need help."

def resolution_update_prompt() -> str:
    return "Glad to hear it is working now. Is there anything else I can help you with?"

def is_unresolved_followup(message: str) -> bool:
    normalized = normalize_issue_text(message)
    if not normalized:
        return False
    unresolved_phrases = (
        "still facing",
        "same problem",
        "same issue",
        "still same",
        "still not",
        "not fixed",
        "not resolved",
        "not working",
        "tried that but",
        "i tried that but",
        "i have tried that",
        "did not work",
        "didnt work",
        "does not work",
        "issue is still",
        "problem is still",
    )
    return any(phrase in normalized for phrase in unresolved_phrases)

def unresolved_followup_prompt(agent: str | None) -> str:
    if agent == "technical":
        return (
            "Thanks for trying that. Since the problem is still happening, "
            "please share the exact app, website, cart, checkout, or payment-page error. "
            "If possible, upload a screenshot in chat and I will raise a technical ticket with those details."
        )
    if agent == "billing":
        return (
            "I understand. Since the billing problem is still not resolved, "
            "please share the transaction ID or bill amount so I can check the next step."
        )
    if agent == "account":
        return (
            "I understand. Since the account issue is still happening, "
            "please tell me whether it is login, verification, password, or blocked account."
        )
    if agent == "order":
        return (
            "I understand. Since the order issue is still not resolved, "
            "please share the order ID so I can check the latest status or raise the next action."
        )
    if agent == "product":
        return (
            "I understand. Since the product or service issue is still happening, "
            "please tell me the product name or service action, and I will continue from there."
        )
    return (
        "I understand. Since the problem is still happening, "
        "please tell me one detail about what failed after trying that, and I will continue from there."
    )

def damaged_product_prompt() -> str:
    return (
        "I'm sorry about that. It sounds like the product was received damaged. "
        "Please upload a clear photo of the damaged product in the chat panel. "
        "Once I receive it, I will check the image and help you with the replacement or return process in the same case."
    )

def extract_order_id(message: str) -> str | None:
    match = re.search(r"\bORD[0-9]{4,}\b", message, flags=re.IGNORECASE)
    return match.group(0).upper() if match else None

def is_cancel_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return "cancel" in normalized and any(word in normalized for word in ("product", "order", "item", "parcel", "package"))

def is_replace_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return any(word in normalized for word in ("replace", "replacement", "exchange")) and any(word in normalized for word in ("product", "order", "item", "parcel", "package"))

def is_return_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return "return" in normalized and any(word in normalized for word in ("product", "order", "item", "parcel", "package"))

def is_track_order_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return any(word in normalized for word in ("track", "tracking", "delivery", "delivered", "shipment", "parcel", "package")) and any(word in normalized for word in ("order", "product", "item", "parcel", "package", "delivery", "shipment", "tracking"))

def is_order_support_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    order_terms = (
        "order",
        "delivery",
        "delivered",
        "shipment",
        "tracking",
        "track",
        "return",
        "refund for order",
        "wrong item",
        "wrong product",
        "damaged item",
        "damaged product",
        "cancel order",
        "replace order",
        "replace product",
        "exchange",
        "pickup",
        "parcel",
        "package",
    )
    return any(term in normalized for term in order_terms)

def is_buy_product_intent(message: str) -> bool:
    normalized = normalize_issue_text(message)
    return any(phrase in normalized for phrase in ("buy", "purchase", "new product", "wanted to buy", "wnated to buy"))

def cancellation_start_prompt() -> str:
    return "Sure, I can help with cancellation. Please share your Order ID and the reason for cancellation."

def replacement_start_prompt() -> str:
    return "Sure, I can help with replacement. Please share your Order ID and tell me what is wrong with the product."

def return_start_prompt() -> str:
    return "Sure, I can help with the return request. Please share your Order ID and the reason for return."

def tracking_start_prompt() -> str:
    return "Sure, I can check the order status. Please share your Order ID so I can check the latest tracking and delivery update."

def order_start_prompt() -> str:
    return "Sure, I can help with your order. Is it about tracking, delivery delay, cancellation, return, replacement, wrong item, or damaged product?"

def buy_product_prompt() -> str:
    return "Sure. What type of product are you looking for, and what is your budget?"

def is_incomplete_filler_message(message: str) -> bool:
    normalized = normalize_issue_text(message)
    filler_messages = {
        "the problem is",
        "my problem is",
        "problem is",
        "my issue is",
        "issue is",
        "i have issue",
        "i have a issue",
        "i have a problem",
        "i am facing",
        "i am having",
        "i want to say",
    }
    return normalized in filler_messages

class LangGraphProcessor(FrameProcessor):
    def __init__(self, stream_id, customer_name, phone_no, account_number, issue_type, workflow_id: str = ""):
        super().__init__()
        self.stream_id = stream_id
        self.workflow_id = workflow_id or ""
        self.workflow_context = selected_workflow_context(self.workflow_id) if self.workflow_id else {}
        self.use_selected_workflow = bool(self.workflow_context.get("workflow_id")) and not is_ecommerce_workflow_context(self.workflow_context)
        verification_state = build_verification_state(
            customer_name=customer_name,
            phone_number=phone_no,
            account_number=account_number,
            customer_identifier=phone_no or account_number,
        )
        self.customer_name = verification_state["customer_name"]
        self.phone_no = verification_state["phone_number"]
        self.account_number = verification_state["account_number"]
        self.customer_identifier = verification_state["customer_identifier"]
        self.issue_type = issue_type
        self.is_verified = verification_state["is_verified"]
        self.verification_status = verification_state["verification_status"]
        if self.use_selected_workflow:
            # Admin-created workflows are industry sandboxes; do not force the
            # ecommerce/telecom customer verification gate before answering.
            self.is_verified = True
            self.verification_status = "verified"
        self.last_processed_text = ""
        self.last_processed_at = 0.0
        self.issue_handled = False
        self.pending_category = None
        self.pending_order_action = None
        self.pending_order_id = None
        self.asked_category_question = False
        self.last_agent = None
        self.last_recommended_products = []
        self.ignore_transcripts_until = 0.0
        self.speaking_lock = asyncio.Lock()
        self.transcription_buffer = ""
        self.transcription_flush_task: asyncio.Task | None = None
        self.utterance_merge_secs = env_float("VOICE_UTTERANCE_MERGE_SECS", 0.35, minimum=0.15)
        self.latest_interim_text = ""
        self.interim_flush_task: asyncio.Task | None = None
        self.interim_flush_secs = env_float("VOICE_INTERIM_FLUSH_SECS", 0.9, minimum=0.35)
        self.waiting_for_chat_form = False
        self.chat_form_reminder_spoken = False

    def save_user_turn(self, message: str) -> None:
        try:
            db.save_chat_message(self.stream_id, self.phone_no or "Unknown", "voice_user", message)
        except Exception as e:
            logger.warning(f"Unable to save synced voice user turn: {e}")

    def save_agent_turn(self, message: str) -> None:
        try:
            db.save_chat_message(self.stream_id, self.phone_no or "Unknown", "voice_agent", message)
        except Exception as e:
            logger.warning(f"Unable to save synced voice agent turn: {e}")

    def save_chat_agent_turn(self, message: str) -> None:
        try:
            db.save_chat_message(self.stream_id, self.phone_no or "Unknown", "agent", message)
        except Exception as e:
            logger.warning(f"Unable to save synced chat agent turn: {e}")

    async def speak_and_save(self, text: str, direction) -> None:
        async with self.speaking_lock:
            print(f"\n[TTS] Bot replied: {text}")
            self.save_agent_turn(text)
            await self.push_frame(LLMFullResponseStartFrame(), direction)
            await self.push_frame(TextFrame(text=text), direction)
            await self.push_frame(LLMFullResponseEndFrame(), direction)
            self.ignore_transcripts_until = time.monotonic() + 2.0

    async def queue_transcription_turn(self, text: str, direction) -> None:
        self.transcription_buffer = merge_transcription_text(self.transcription_buffer, text)
        if self.transcription_flush_task and not self.transcription_flush_task.done():
            self.transcription_flush_task.cancel()
        self.transcription_flush_task = asyncio.create_task(
            self.flush_transcription_turn(direction)
        )

    async def flush_transcription_turn(self, direction) -> None:
        try:
            await asyncio.sleep(self.utterance_merge_secs)
        except asyncio.CancelledError:
            return

        customer_message = self.transcription_buffer.strip()
        self.transcription_buffer = ""
        if customer_message:
            await self.process_frame(TextFrame(text=customer_message), direction)

    async def queue_interim_turn(self, text: str, direction) -> None:
        self.latest_interim_text = text.strip()
        if self.interim_flush_task and not self.interim_flush_task.done():
            self.interim_flush_task.cancel()
        self.interim_flush_task = asyncio.create_task(self.flush_interim_turn(direction))

    async def flush_interim_turn(self, direction) -> None:
        try:
            await asyncio.sleep(self.interim_flush_secs)
        except asyncio.CancelledError:
            return
        text = self.latest_interim_text.strip()
        self.latest_interim_text = ""
        if text:
            logger.debug(f"Processing interim transcript fallback: {text}")
            await self.process_frame(TextFrame(text=text), direction)

    def seed_initial_call_state(self, config: dict, greeting: str) -> None:
        try:
            graph = get_graph()
            current_state = graph.get_state(config)
            state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
            existing_messages = state_values.get("messages", []) or []
            graph.update_state(config, {
                "customer_name": self.customer_name,
                "phone_number": self.phone_no,
                "account_number": self.account_number,
                "customer_identifier": self.customer_identifier,
                "issue_type": self.issue_type,
                "is_verified": self.is_verified,
                "verification_status": self.verification_status,
                "verification_action": "wait",
                "messages": [*existing_messages, AIMessage(content=greeting)],
            })
            logger.info(f"Seeded call state for stream {self.stream_id}")
        except Exception as e:
            logger.warning(f"Unable to seed initial call state for stream {self.stream_id}: {e}")

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)

        if isinstance(frame, InterimTranscriptionFrame):
            logger.debug(f"Ignoring interim transcription: {frame.text}")
            if frame.text and frame.text.strip() and frame.text.strip() != "INIT":
                await self.queue_interim_turn(frame.text, direction)
            return
        
        if isinstance(frame, TranscriptionFrame):
            customer_message = frame.text.strip()
            if not customer_message:
                return
            self.latest_interim_text = ""
            if self.interim_flush_task and not self.interim_flush_task.done():
                self.interim_flush_task.cancel()
            if customer_message == "INIT":
                if self.transcription_flush_task and not self.transcription_flush_task.done():
                    self.transcription_flush_task.cancel()
                self.transcription_buffer = ""
            else:
                await self.queue_transcription_turn(customer_message, direction)
                return

        if isinstance(frame, TextFrame):
            customer_message = frame.text.strip()
            if not customer_message:
                return
            normalized_message = normalize_issue_text(customer_message)
            now = time.monotonic()
            if customer_message != "INIT" and now < self.ignore_transcripts_until:
                if not classify_issue(customer_message) and not self.pending_category:
                    logger.debug(f"Ignoring likely bot audio echo during cooldown: {customer_message}")
                    return
            bot_prompt_echoes = (
                "please tell me the problem",
                "please describe whether",
                "i have noted your issue",
                "is there any other problem",
                "your issue has been routed",
                "will get resolved soon",
                "before we continue",
                "your profile has been verified",
                "what is the main problem",
                "app not working website error",
                "wrong charge refund pending",
                "login problem account blocked",
                "activation cancellation upgrade",
                "delivery delay tracking issue",
            )
            if any(phrase in normalized_message for phrase in bot_prompt_echoes):
                logger.debug(f"Ignoring bot prompt echo from STT: {customer_message}")
                return
            if normalized_message == self.last_processed_text and now - self.last_processed_at < 8:
                logger.debug(f"Ignoring duplicate transcription: {customer_message}")
                return
            if customer_message != "INIT" and is_incomplete_filler_message(customer_message):
                logger.debug(f"Ignoring incomplete filler transcription: {customer_message}")
                return
            self.last_processed_text = normalized_message
            self.last_processed_at = now
                
            print(f"\n[USER] Customer said: {customer_message}")
            
            config = {"configurable": {"thread_id": self.stream_id}}
            
            # Special case for initialization message
            if customer_message == "INIT":
                greeting = (
                    selected_workflow_greeting(self.workflow_context)
                    if self.use_selected_workflow
                    else
                    verification_success_prompt(self.customer_name)
                    if self.is_verified
                    else verification_prompt()
                )
                logger.info(f"Sending initial greeting for stream {self.stream_id}")
                print(f"\n[TTS] Bot replied: {greeting}")
                self.save_agent_turn(greeting)
                await self.push_frame(LLMFullResponseStartFrame(), direction)
                await self.push_frame(TextFrame(text=greeting), direction)
                await self.push_frame(LLMFullResponseEndFrame(), direction)
                self.ignore_transcripts_until = time.monotonic() + 2.0

                asyncio.create_task(asyncio.to_thread(self.seed_initial_call_state, config, greeting))
                return
            else:
                graph = get_graph()
                self.save_user_turn(customer_message)
                state_update = {
                    "customer_name": self.customer_name,
                    "phone_number": self.phone_no,
                    "account_number": self.account_number,
                    "customer_identifier": self.customer_identifier,
                    "issue_type": customer_message,
                    "is_verified": self.is_verified,
                    "verification_status": self.verification_status,
                    "verification_action": "continue" if self.is_verified else "wait",
                    "messages": [HumanMessage(content=customer_message)]
                }
                current_state_for_context = graph.get_state(config)
                state_values_for_context = (
                    current_state_for_context.values
                    if current_state_for_context and hasattr(current_state_for_context, "values")
                    else {}
                )
                previous_reply = latest_ai_text_from_messages(state_values_for_context.get("messages", []))
                if self.is_verified and is_call_closing_message(customer_message):
                    final_response = closing_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "CALL_CLOSING",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    await self.push_frame(EndFrame(), direction)
                    return
                if self.waiting_for_chat_form:
                    try:
                        pending_form = db.get_pending_session_form(self.stream_id)
                    except Exception:
                        pending_form = None
                    if pending_form:
                        normalized_pending_text = normalize_issue_text(customer_message)
                        form_help_requested = any(term in normalized_pending_text for term in (
                            "form", "chat", "didnt receive", "did not receive", "not received",
                            "nothing received", "not visible", "cant see", "can't see",
                            "where is it", "send again", "resend",
                        ))
                        if form_help_requested:
                            final_response = (
                                f"The {pending_form.get('title') or 'form'} is ready in chat. "
                                "Please check the chat panel and submit it there. You can also continue asking me questions on the call."
                            )
                            self.save_chat_agent_turn(f"{pending_form.get('title') or 'Form'} is ready in chat. Please fill and submit it to continue.")
                            graph.update_state(config, {
                                **state_update,
                                "next_agent": "general",
                                "intent": "WAITING_FOR_CHAT_FORM",
                                "sentiment": "CALM",
                                "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                            })
                            await self.speak_and_save(final_response, direction)
                            return
                        self.chat_form_reminder_spoken = False
                        # Do not block the call while a form is pending. The caller may ask
                        # pricing, availability, status, or clarification before submitting.
                    self.waiting_for_chat_form = False
                    self.chat_form_reminder_spoken = False
                if self.is_verified and self.use_selected_workflow:
                    form_type, form_title, form_fields = selected_workflow_form_kind(self.workflow_context, customer_message)
                    if form_type and form_fields:
                        try:
                            db.create_or_replace_session_form(
                                self.stream_id,
                                self.phone_no or "Unknown",
                                self.workflow_id,
                                form_type,
                                form_title,
                                form_fields,
                            )
                            final_response = selected_workflow_form_handoff_reply(form_type, form_title)
                            self.waiting_for_chat_form = True
                            self.chat_form_reminder_spoken = False
                            self.save_chat_agent_turn(f"{form_title} is ready in chat. Please fill and submit it to continue.")
                            graph.update_state(config, {
                                **state_update,
                                "next_agent": f"{self.workflow_context.get('industry_label') or 'Workflow'} Assistant",
                                "intent": "CHAT_FORM_HANDOFF",
                                "sentiment": "CALM",
                                "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                            })
                            await self.speak_and_save(final_response, direction)
                            return
                        except Exception as form_err:
                            logger.warning("Unable to create synced chat form for stream {}: {}", self.stream_id, form_err)

                    runtime_agent = f"{self.workflow_context.get('industry_label') or 'Workflow'} Assistant"
                    final_response = selected_workflow_voice_reply(self.workflow_context, customer_message)
                    if env_bool("VOICE_USE_ADMIN_RUNTIME", False):
                        runtime_response, runtime_agent_from_api = await selected_workflow_chat_runtime_reply(
                            self.workflow_id,
                            self.stream_id,
                            customer_message,
                        )
                        if runtime_response:
                            final_response = runtime_response
                            runtime_agent = runtime_agent_from_api or runtime_agent
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": runtime_agent,
                        "intent": "SELECTED_WORKFLOW_SUPPORT",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.is_verified and is_positive_confirmation(customer_message) and is_purchase_proceed_context(previous_reply):
                    selected_product = product_from_text(previous_reply)
                    final_response = confirmed_order_followup_prompt(selected_product)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "product",
                        "intent": "PRODUCT_SERVICE_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.is_verified and is_service_experience_question(customer_message):
                    final_response = service_experience_prompt(customer_message)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": detect_voice_sentiment(customer_message),
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.is_verified and is_greeting_message(customer_message):
                    final_response = greeting_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.is_verified and is_positive_resolution_update(customer_message):
                    final_response = resolution_update_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": state_update.get("next_agent", "general"),
                        "intent": state_update.get("intent", "GENERAL_INQUIRY"),
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.is_verified and is_missing_order_id_message(customer_message):
                    missing_order_result = missing_order_id_prompt(self.phone_no)
                    if missing_order_result.chat_message:
                        self.save_chat_agent_turn(missing_order_result.chat_message)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [
                            HumanMessage(content=customer_message),
                            AIMessage(content=missing_order_result.chat_message or missing_order_result.voice_reply),
                            AIMessage(content=missing_order_result.voice_reply),
                        ],
                    })
                    await self.speak_and_save(missing_order_result.voice_reply, direction)
                    return
                if self.is_verified and is_closing_response(customer_message):
                    final_response = closing_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    await self.push_frame(EndFrame(), direction)
                    return
                if self.is_verified and is_acknowledgement_only(customer_message):
                    final_response = acknowledgement_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": state_update.get("next_agent", "general"),
                        "intent": state_update.get("intent", "GENERAL_INQUIRY"),
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if not self.is_verified:
                    customer, matched_identifier = resolve_customer(
                        identifier=customer_message,
                        phone_number=self.phone_no,
                        account_number=self.account_number,
                    )
                    if customer and (is_identifier_message(customer_message) or self.customer_name != "Customer"):
                        self.is_verified = True
                        self.verification_status = "verified"
                        self.customer_name = customer["name"]
                        self.phone_no = customer["phone_no"]
                        self.account_number = customer["account_number"]
                        self.customer_identifier = matched_identifier or self.customer_identifier
                        final_response = verification_success_prompt(self.customer_name)
                        logger.info(f"Verified caller for stream {self.stream_id}: {self.customer_identifier}")
                    else:
                        self.verification_status = "failed" if is_identifier_message(customer_message) else "pending"
                        final_response = (
                            verification_retry_prompt()
                            if is_identifier_message(customer_message)
                            else verification_prompt()
                        )
                        logger.info(f"Verification pending for stream {self.stream_id}: {customer_message}")
                    graph.update_state(config, {
                        "customer_name": self.customer_name,
                        "phone_number": self.phone_no,
                        "account_number": self.account_number,
                        "customer_identifier": self.customer_identifier,
                        "issue_type": self.issue_type,
                        "is_verified": self.is_verified,
                        "verification_status": self.verification_status,
                        "verification_action": "wait" if not self.is_verified else "continue",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    self.ignore_transcripts_until = time.monotonic() + 2.0
                    return
                order_id = extract_order_id(customer_message)
                normalized_for_action = normalize_issue_text(customer_message)

                product_result = product_fast_response(
                    customer_message,
                    self.last_recommended_products,
                )
                if product_result.voice_reply:
                    self.last_agent = "product"
                    if product_result.products:
                        self.last_recommended_products = product_result.products
                    if product_result.chat_message:
                        self.save_chat_agent_turn(product_result.chat_message)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "product",
                        "intent": "PRODUCT_SERVICE_ISSUE",
                        "sentiment": "CALM",
                        "messages": [
                            HumanMessage(content=customer_message),
                            AIMessage(content=product_result.chat_message or product_result.voice_reply),
                            AIMessage(content=product_result.voice_reply),
                        ],
                    })
                    logger.info("Used fast product purchase/recommendation reply for stream {}.", self.stream_id)
                    await self.speak_and_save(product_result.voice_reply, direction)
                    return

                if self.pending_order_action:
                    if order_id:
                        self.pending_order_id = order_id
                        if self.pending_order_action == "cancel":
                            final_response = "Thank you. May I know the reason for cancellation?"
                        elif self.pending_order_action == "return":
                            final_response = "Thank you. Please tell me the reason for return."
                        else:
                            final_response = "Thank you. Please tell me the reason for replacement."
                        await self.speak_and_save(final_response, direction)
                        return

                    if self.pending_order_id and self.pending_order_action == "cancel":
                        result = json.loads(db.cancel_order(self.pending_order_id))
                        if result.get("success"):
                            final_response = (
                                f"Your order {result['order_id']} has been cancelled successfully. "
                                f"Refund Amount: Rs.{result.get('refund_amount', 0)}. "
                                f"Expected Refund Date: {result.get('expected_refund_date', 'Within 5 business days')}. "
                                "Is there anything else I can help you with?"
                            )
                        else:
                            final_response = f"I'm sorry. {result.get('message', 'This order cannot be cancelled right now.')} Is there anything else I can help you with?"
                        self.pending_order_action = None
                        self.pending_order_id = None
                        await self.speak_and_save(final_response, direction)
                        return

                    if self.pending_order_id and self.pending_order_action == "replace":
                        order = json.loads(db.get_order_details(self.pending_order_id))
                        if order.get("found"):
                            products = json.loads(db.search_products(category=order.get("product_category", ""), max_price=0)).get("products", [])
                            suggestions = [
                                f"{idx + 1}. {product['name']} - Rs.{product['price']}"
                                for idx, product in enumerate(products[:3])
                                if product.get("product_id") != order.get("product_id")
                            ]
                            suggestion_text = " ".join(suggestions) if suggestions else "I could not find a close replacement option in stock."
                            final_response = (
                                f"Thank you. I checked your order {self.pending_order_id}. "
                                f"The original product is {order.get('product_name')}. "
                                f"For replacement, I can suggest: {suggestion_text} "
                                "Please confirm which option you prefer, or upload a product image if the item is damaged."
                            )
                        else:
                            final_response = "I could not find that Order ID. Please check and share the correct Order ID."
                        self.pending_order_action = None
                        self.pending_order_id = None
                        await self.speak_and_save(final_response, direction)
                        return

                    if self.pending_order_id and self.pending_order_action == "return":
                        result = json.loads(db.initiate_return(self.pending_order_id))
                        if result.get("success"):
                            final_response = (
                                f"Thank you. I have started the return for order {result.get('order_id', self.pending_order_id)}. "
                                f"Pickup is scheduled for {result.get('pickup_date', 'the next available slot')}, "
                                f"and the refund amount is Rs.{result.get('refund_amount', 0)}."
                            )
                        else:
                            final_response = f"I'm sorry. {result.get('message', 'I could not start the return right now.')}"
                        self.pending_order_action = None
                        self.pending_order_id = None
                        await self.speak_and_save(final_response, direction)
                        return

                if is_cancel_intent(customer_message):
                    self.pending_order_action = "cancel"
                    self.pending_order_id = order_id
                    final_response = (
                        "Thank you. May I know the reason for cancellation?"
                        if order_id
                        else cancellation_start_prompt()
                    )
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return

                if is_replace_intent(customer_message):
                    self.pending_order_action = "replace"
                    self.pending_order_id = order_id
                    final_response = (
                        "Thank you. Please tell me the reason for replacement."
                        if order_id
                        else replacement_start_prompt()
                    )
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return

                if is_return_intent(customer_message):
                    self.pending_order_action = "return"
                    self.pending_order_id = order_id
                    final_response = (
                        "Thank you. Please tell me the reason for return."
                        if order_id
                        else return_start_prompt()
                    )
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return

                if is_track_order_intent(customer_message):
                    if order_id:
                        order = json.loads(db.get_order_details(order_id))
                        if order.get("found"):
                            final_response = (
                                f"I checked order {order_id}. Status is {order.get('status', 'available')} "
                                f"for {order.get('product_name', 'your product')}. "
                                f"Expected delivery is {order.get('expected_delivery', 'not available')}."
                            )
                        else:
                            final_response = "I could not find that Order ID. Please check and share the correct Order ID."
                    else:
                        final_response = tracking_start_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": detect_voice_sentiment(customer_message),
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return

                if is_buy_product_intent(customer_message) and not any(word in normalized_for_action for word in ("smartwatch", "headphone", "shoe", "speaker", "phone", "under", "budget", "rs", "rupee")):
                    final_response = buy_product_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "product",
                        "intent": "PRODUCT_SERVICE_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return

                if is_damage_order_issue(customer_message):
                    final_response = damaged_product_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    self.ignore_transcripts_until = time.monotonic() + 2.0
                    return

                if is_order_support_intent(customer_message):
                    final_response = order_start_prompt()
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": detect_voice_sentiment(customer_message),
                        "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                    })
                    await self.speak_and_save(final_response, direction)
                    return
                if self.pending_category:
                    state_update["issue_type"] = f"{self.pending_category}: {customer_message}"
                    self.last_agent = self.pending_category
                    graph.update_state(config, state_update | {
                        "next_agent": self.pending_category,
                        "messages": [HumanMessage(content=customer_message)],
                    })
                    graph_started_at = time.monotonic()
                    result = await asyncio.to_thread(graph.invoke, state_update | {
                        "next_agent": self.pending_category,
                        "messages": [HumanMessage(content=customer_message)],
                    }, config)
                    logger.info(
                        "LangGraph pending-category turn for stream {} completed in {:.2f}s.",
                        self.stream_id,
                        time.monotonic() - graph_started_at,
                    )
                    final_response = result["messages"][-1].content
                    pending_category = self.pending_category
                    self.pending_category = None
                    logger.info(
                        f"Handled pending {pending_category} detail for stream {self.stream_id}: {customer_message}"
                    )
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    self.ignore_transcripts_until = time.monotonic() + 2.0
                    return

                local_route = classify_issue(customer_message)
                if local_route:
                    self.last_agent = local_route["next_agent"]
                    graph.update_state(config, state_update | local_route)
                    if is_category_only_message(customer_message, local_route["next_agent"]):
                        self.pending_category = local_route["next_agent"]
                        final_response = category_options_prompt(self.pending_category)
                        logger.info(
                            f"Asked follow-up options for {self.pending_category} in stream {self.stream_id}"
                        )
                        print(f"\n[TTS] Bot replied: {final_response}")
                        self.save_agent_turn(final_response)
                        await self.push_frame(LLMFullResponseStartFrame(), direction)
                        await self.push_frame(TextFrame(text=final_response), direction)
                        await self.push_frame(LLMFullResponseEndFrame(), direction)
                        self.ignore_transcripts_until = time.monotonic() + 2.0
                        return

                    if local_route["next_agent"] == "general":
                        final_response = category_question_prompt()
                        self.asked_category_question = True
                        logger.info(f"Asked category question for stream {self.stream_id}: {customer_message}")
                        print(f"\n[TTS] Bot replied: {final_response}")
                        self.save_agent_turn(final_response)
                        await self.push_frame(LLMFullResponseStartFrame(), direction)
                        await self.push_frame(TextFrame(text=final_response), direction)
                        await self.push_frame(LLMFullResponseEndFrame(), direction)
                        self.ignore_transcripts_until = time.monotonic() + 2.0
                        return

                    state_update = state_update | local_route
                    fast_result = fast_voice_reply(
                        local_route["next_agent"],
                        customer_message,
                        self.phone_no,
                        self.account_number,
                    )
                    fast_response = fast_result.voice_reply
                    if not fast_response:
                        fast_response = generic_agent_fast_response(
                            local_route["next_agent"],
                            customer_message,
                        )
                    if fast_response:
                        if fast_result.chat_message:
                            self.save_chat_agent_turn(fast_result.chat_message)
                        if local_route["next_agent"] == "product":
                            category = extract_product_category(customer_message)
                            budget = extract_budget(customer_message)
                            if category:
                                self.last_recommended_products = search_catalog_products(category=category, budget=budget)[:3]
                        graph.update_state(config, {
                            **state_update,
                            "messages": [HumanMessage(content=customer_message), AIMessage(content=fast_response)],
                        })
                        logger.info(
                            "Used fast voice reply for stream {} with agent {}.",
                            self.stream_id,
                            local_route["next_agent"],
                        )
                        await self.speak_and_save(fast_response, direction)
                        return

                if not local_route:
                    if is_unresolved_followup(customer_message):
                        previous_agent = self.last_agent
                        if not previous_agent:
                            current_state = graph.get_state(config)
                            state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
                            previous_agent = state_values.get("next_agent")

                        if previous_agent and previous_agent != "general":
                            self.last_agent = previous_agent
                            final_response = unresolved_followup_prompt(previous_agent)
                            graph.update_state(config, {
                                **state_update,
                                "next_agent": previous_agent,
                                "sentiment": "FRUSTRATED",
                                "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                            })
                            logger.info(
                                "Handled unresolved follow-up for stream {} with previous agent {}.",
                                self.stream_id,
                                previous_agent,
                            )
                            await self.speak_and_save(final_response, direction)
                            return

                    if is_unresolved_followup(customer_message):
                        final_response = unresolved_followup_prompt(None)
                        graph.update_state(config, {
                            **state_update,
                            "next_agent": "general",
                            "sentiment": "FRUSTRATED",
                            "messages": [HumanMessage(content=customer_message), AIMessage(content=final_response)],
                        })
                        logger.info(
                            "Handled unresolved follow-up for stream {} without previous agent.",
                            self.stream_id,
                        )
                        await self.speak_and_save(final_response, direction)
                        return

                    final_response = category_question_prompt()
                    self.asked_category_question = True
                    logger.info(f"Asked category question for unclassified stream {self.stream_id}: {customer_message}")
                    print(f"\n[TTS] Bot replied: {final_response}")
                    self.save_agent_turn(final_response)
                    await self.push_frame(LLMFullResponseStartFrame(), direction)
                    await self.push_frame(TextFrame(text=final_response), direction)
                    await self.push_frame(LLMFullResponseEndFrame(), direction)
                    self.ignore_transcripts_until = time.monotonic() + 2.0
                    return
            
            try:
                # Run the synchronous graph.invoke in a separate thread so we don't block the Pipecat audio event loop
                graph_started_at = time.monotonic()
                result = await asyncio.to_thread(graph.invoke, state_update, config)
                logger.info(
                    "LangGraph voice turn for stream {} completed in {:.2f}s.",
                    self.stream_id,
                    time.monotonic() - graph_started_at,
                )
                final_response = result["messages"][-1].content
                
                end_call = False
                if "[END_CALL]" in final_response:
                    end_call = True
                    final_response = final_response.replace("[END_CALL]", "").strip()
                else:
                    end_call = True

                print(f"\n[TTS] Bot replied: {final_response}")
                self.save_agent_turn(final_response)
                
                await self.push_frame(LLMFullResponseStartFrame(), direction)
                await self.push_frame(TextFrame(text=final_response), direction)
                await self.push_frame(LLMFullResponseEndFrame(), direction)
                
                self.ignore_transcripts_until = time.monotonic() + 2.0
                
            except Exception as e:
                logger.error(f"Error invoking graph: {e}")
                if is_rate_limit_error(e):
                    error_msg = offline_specialist_reply(customer_message)
                    fallback_route = classify_issue(customer_message)
                    self.issue_handled = bool(fallback_route and fallback_route["next_agent"] != "general")
                    logger.warning("Groq rate limit hit; using offline specialist fallback.")
                else:
                    error_msg = "I'm sorry, I am having trouble connecting to my backend systems right now."
                print(f"\n[TTS] Bot replied: {error_msg}")
                self.save_agent_turn(error_msg)
                await self.push_frame(LLMFullResponseStartFrame(), direction)
                await self.push_frame(TextFrame(text=error_msg), direction)
                await self.push_frame(LLMFullResponseEndFrame(), direction)
        else:
            await self.push_frame(frame, direction)

async def speak_pending_chat_notifications(
    langgraph_proc: LangGraphProcessor,
    stop_event: asyncio.Event,
):
    while not stop_event.is_set():
        try:
            notifications = await asyncio.to_thread(
                db.claim_pending_voice_notifications,
                langgraph_proc.stream_id,
            )
            for notification in notifications:
                message = notification.get("message", "").strip()
                if message:
                    logger.info(
                        "Speaking chat upload notification #{} for stream {}",
                        notification.get("id"),
                        langgraph_proc.stream_id,
                    )
                    await langgraph_proc.speak_and_save(message, FrameDirection.DOWNSTREAM)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"Unable to speak pending chat notification: {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=1.5)
        except asyncio.TimeoutError:
            pass


async def save_audio(server_name: str, audio: bytes, sample_rate: int, num_channels: int):
    """
    Saves audio data to a WAV file in the 'recordings' directory.
    The filename includes the server name and a timestamp for uniqueness.
    """
    if len(audio) > 0:
        filename = os.path.join(
            RECORDINGS_DIR,
            f"{server_name}_recording_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
        )
        with io.BytesIO() as buffer:
            with wave.open(buffer, "wb") as wf:
                wf.setsampwidth(2) # 16-bit audio
                wf.setnchannels(num_channels)
                wf.setframerate(sample_rate)
                wf.writeframes(audio)
            async with aiofiles.open(filename, "wb") as file:
                await file.write(buffer.getvalue())
        logger.info(f"Merged audio saved to {filename}")
    else:
        logger.info("No audio data to save")


async def run_bot(websocket_client: WebSocket, stream_id: str, testing: bool,
                  customer_name: str, issue_type: str, phone_no: str, account_number: str = "Unknown",
                  call_control_id: str = None, api_key: str = None,
                  inbound_encoding: str = "PCMU", outbound_encoding: str = "PCMU",
                  graph_thread_id: str = None, workflow_id: str = ""):
    """
    Runs the AI interview bot, handling WebSocket communication, STT, LLM, and TTS.
    It also manages conversation logging and audio recording.
    """
    vad_stop_secs = env_float("VOICE_VAD_STOP_SECS", 0.25, minimum=0.15)
    vad_confidence = env_float("VOICE_VAD_CONFIDENCE", 0.5, minimum=0.1)
    deepgram_endpointing_ms = env_int("DEEPGRAM_ENDPOINTING_MS", 180, minimum=80)
    logger.info(
        "Voice latency settings: VAD stop={}s, VAD confidence={}, Deepgram endpointing={}ms.",
        vad_stop_secs,
        vad_confidence,
        deepgram_endpointing_ms,
    )

    transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False, # Twilio expects raw mulaw audio without WAV headers
            vad_enabled=True,
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(
                    stop_secs=vad_stop_secs,
                    confidence=vad_confidence,
                )
            ),
            vad_audio_passthrough=True, # Pass VAD audio to STT
            serializer=TwilioFrameSerializer(
                stream_sid=stream_id,
                call_sid=call_control_id,
                account_sid=os.getenv("TWILIO_ACCOUNT_SID"),
                auth_token=os.getenv("TWILIO_AUTH_TOKEN"),
            ), # Serialize frames for Twilio
        ),
    )

    # Deepgram handles both STT and TTS for the phone bot.
    deepgram_api_key = os.getenv("DEEPGRAM_API_KEY")
    deepgram_tts_voice = os.getenv("DEEPGRAM_TTS_VOICE", "aura-2-helena-en")

    if not deepgram_api_key:
        logger.error("DEEPGRAM_API_KEY environment variable is missing.")
        raise ValueError("DEEPGRAM_API_KEY environment variable is required.")
    logger.info(
        "Using Deepgram TTS voice={}",
        deepgram_tts_voice,
    )

    stt = DeepgramSTTService(
        api_key=deepgram_api_key,
        audio_passthrough=True,
        settings=DeepgramSTTService.Settings(
            model="nova-2",
            language="en-IN",
            endpointing=deepgram_endpointing_ms,
        ),
    )

    tts = DeepgramTTSService(
        api_key=deepgram_api_key,
        sample_rate=48000,
        encoding="linear16",
        settings=DeepgramTTSService.Settings(
            voice=deepgram_tts_voice,
            language="en",
        ),
    )

    conversation_thread_id = graph_thread_id or stream_id
    langgraph_proc = LangGraphProcessor(conversation_thread_id, customer_name, phone_no, account_number, issue_type, workflow_id=workflow_id)

    # AudioBufferProcessor captures all audio passing through it
    audiobuffer = AudioBufferProcessor(user_continuous_stream=not testing)

    # Define the pipeline for audio and text processing
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            langgraph_proc,
            tts,
            transport.output(),
            audiobuffer,
        ]
    )

    # Define pipeline task parameters
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000, # Twilio audio input sample rate
            audio_out_sample_rate=48000, # Twilio audio output sample rate
            allow_interruptions=True, # Let callers interrupt/barge in like a natural phone agent.
        ),
    )
    notification_stop_event = asyncio.Event()
    notification_task = None
    speak_chat_notifications = env_bool("VOICE_SPEAK_CHAT_NOTIFICATIONS", True)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        """
        Handler for when the WebSocket client (Twilio) connects.
        Starts audio recording and kicks off the conversation.
        """
        nonlocal notification_task
        await audiobuffer.start_recording()
        logger.debug("Sending initial context frame to LLM to kick off conversation.")
        notification_stop_event.clear()
        if speak_chat_notifications:
            notification_task = asyncio.create_task(
                speak_pending_chat_notifications(langgraph_proc, notification_stop_event)
            )
        # Sending an INIT frame triggers LangGraph to generate its first response
        await task.queue_frames([TranscriptionFrame(text="INIT", user_id="user", timestamp="0")])


    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        """
        Handler for when the WebSocket client (Twilio) disconnects.
        Saves any remaining buffered audio and the full conversation log.
        """
        logger.info("Client disconnected. Audio chunks are being saved in the 'recordings' directory.")
        notification_stop_event.set()
        if notification_task:
            notification_task.cancel()
            try:
                await notification_task
            except asyncio.CancelledError:
                pass
        
        # Save conversation log to JSON file
        # The stream_id provides a unique identifier for each call session
        conversation_filename = os.path.join(
            CONVERSATION_LOG_DIR,
            f"conversation_{conversation_thread_id}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        try:
            from graph.workflow import graph
            config = {"configurable": {"thread_id": conversation_thread_id}}
            state = graph.get_state(config)
            
            # Extract messages and serialize to dicts
            messages = []
            if state and hasattr(state, 'values') and 'messages' in state.values:
                for msg in state.values['messages']:
                    messages.append({"role": msg.type, "content": msg.content})

            async with aiofiles.open(conversation_filename, "w") as f:
                await f.write(json.dumps(messages, indent=2))
            logger.info(f"Conversation log saved to {conversation_filename}")
        except Exception as e:
            logger.error(f"Error saving conversation log: {e}")

        # Cancel the pipeline task to clean up resources
        await task.cancel()
        logger.info("Pipeline task cancelled.")

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        """
        Handler for when AudioBufferProcessor has accumulated audio data.
        This is called periodically to save chunks of the conversation audio.
        """
        # Safely get port for server_name, fallback to 'unknown' if not available
        port = getattr(getattr(websocket_client, 'client', None), 'port', 'unknown')
        server_name = f"server_{port}"
        # The event handler signature should provide audio, sample_rate, num_channels
        # If not, log an error
        if audio is None or sample_rate is None or num_channels is None:
            logger.error("on_audio_data handler missing required parameters: audio, sample_rate, num_channels")
            return
        await save_audio(server_name, audio, sample_rate, num_channels)

    # Initialize and run the pipeline runner
    runner = PipelineRunner(handle_sigint=False, force_gc=True)

    # Run the main pipeline task until it's cancelled
    await runner.run(task)

from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.frames.frames import TextFrame, Frame, LLMMessagesAppendFrame, OutputTransportMessageFrame
from pipecat.processors.frame_processor import FrameProcessor, FrameDirection

class ChatSerializer(FrameSerializer):
    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, TextFrame):
            return json.dumps({"text": frame.text})
        elif isinstance(frame, OutputTransportMessageFrame):
            return json.dumps(frame.message)
        return None

    async def deserialize(self, data: str | bytes) -> Frame | None:
        try:
            message = json.loads(data)
            if "text" in message:
                return LLMMessagesAppendFrame(
                    messages=[{"role": "user", "content": message["text"]}],
                    run_llm=True
                )
        except Exception:
            pass
        return None

class TextToTransportProcessor(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        
        if isinstance(frame, TextFrame) and frame.text.strip():
            await self.push_frame(OutputTransportMessageFrame(message={"text": frame.text}), direction)

async def run_text_bot(websocket_client: WebSocket, stream_id: str, testing: bool,
                  customer_name: str, issue_type: str, phone_no: str, account_number: str = "Unknown"):
    """
    Runs the AI interview bot for text-based web chat, omitting STT and TTS.
    """
    transport = FastAPIWebsocketTransport(
        websocket=websocket_client,
        params=FastAPIWebsocketParams(
            audio_in_enabled=False,
            audio_out_enabled=False,
            vad_enabled=False,
            serializer=ChatSerializer(),
        ),
    )

    langgraph_proc = LangGraphProcessor(stream_id, customer_name, phone_no, account_number, issue_type)

    pipeline = Pipeline(
        [
            transport.input(),
            langgraph_proc,
            TextToTransportProcessor(),
            transport.output(),
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            allow_interruptions=False, 
        ),
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.debug("Sending initial text frame to LangGraph to kick off text conversation.")
        await task.queue_frames([TextFrame(text="INIT")])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Chat Client disconnected.")
        conversation_filename = os.path.join(
            CONVERSATION_LOG_DIR,
            f"chat_{stream_id}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        try:
            from graph.workflow import graph
            config = {"configurable": {"thread_id": stream_id}}
            state = graph.get_state(config)
            
            messages = []
            if state and hasattr(state, 'values') and 'messages' in state.values:
                for msg in state.values['messages']:
                    messages.append({"role": msg.type, "content": msg.content})

            async with aiofiles.open(conversation_filename, "w") as f:
                await f.write(json.dumps(messages, indent=2))
            logger.info(f"Chat log saved to {conversation_filename}")
        except Exception as e:
            logger.error(f"Error saving chat log: {e}")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False, force_gc=True)
    await runner.run(task)


