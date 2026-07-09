# server.py
import argparse
import aiohttp
import base64
import json
import os
import re
import urllib.error
import urllib.request
import uvicorn
import asyncio
from contextlib import asynccontextmanager
import uuid
import sqlite3
from typing import Optional
from fastapi import FastAPI, WebSocket, Request, Form, BackgroundTasks, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from dotenv import load_dotenv
from loguru import logger
from twilio.rest import Client
from pydantic import BaseModel

load_dotenv(override=True)

from bot import (
    product_fast_response,
    run_bot,
    run_text_bot,
    selected_workflow_form_handoff_reply,
    selected_workflow_form_kind,
)
import db
from verification import build_verification_state, verification_prompt, verification_success_prompt

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up Generic Customer Support server...")
    yield

app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

templates = Jinja2Templates(directory="templates")
FRONTEND_DIST_DIR = os.path.join(os.path.dirname(__file__), "frontend", "dist")
FRONTEND_ASSETS_DIR = os.path.join(FRONTEND_DIST_DIR, "assets")

if os.path.isdir(FRONTEND_ASSETS_DIR):
    app.mount("/assets", StaticFiles(directory=FRONTEND_ASSETS_DIR), name="frontend-assets")

twilio_client = Client(
    os.getenv("TWILIO_ACCOUNT_SID"),
    os.getenv("TWILIO_AUTH_TOKEN")
)

call_data_store = {}
call_status_store = {}


ACKNOWLEDGEMENT_WORDS = {
    "ok",
    "okay",
    "fine",
    "alright",
    "sure",
    "yes",
    "yeah",
    "yep",
    "got",
    "it",
    "understood",
    "thanks",
    "thank",
    "you",
    "sir",
}

ACKNOWLEDGEMENT_PHRASES = {
    "ok",
    "okay",
    "ok fine",
    "okay fine",
    "fine",
    "alright",
    "sure",
    "sure sir",
    "yes",
    "yes sir",
    "got it",
    "understood",
    "thanks",
    "thank you",
    "thank you sir",
}


def normalize_support_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9+]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_acknowledgement_only_message(text: str) -> bool:
    normalized = normalize_support_text(text)
    if not normalized:
        return False
    if "?" in text:
        return False
    action_terms = {
        "but",
        "still",
        "not",
        "issue",
        "problem",
        "return",
        "replace",
        "cancel",
        "track",
        "buy",
        "purchase",
        "refund",
        "payment",
        "order",
        "delivery",
        "login",
        "password",
        "error",
        "broken",
        "damaged",
    }
    words = normalized.split()
    if any(word in action_terms for word in words):
        return False
    return normalized in ACKNOWLEDGEMENT_PHRASES or all(word in ACKNOWLEDGEMENT_WORDS for word in words)


def acknowledgement_chat_reply(text: str) -> str:
    normalized = normalize_support_text(text)
    if "thank" in normalized or "thanks" in normalized:
        return "You're welcome. This chat will stay open if you need anything else."
    return "Okay. I will keep this case open, so you can message anytime if you need more help."


def is_positive_confirmation(text: str) -> bool:
    normalized = normalize_support_text(text)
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


def latest_ai_text(messages: list) -> str:
    for message in reversed(messages or []):
        if getattr(message, "type", "") == "ai":
            return str(getattr(message, "content", "") or "")
    return ""


def product_from_text(text: str) -> dict | None:
    normalized = normalize_support_text(text)
    for product in db.get_all_products():
        product_name = normalize_support_text(str(product.get("name", "")))
        product_id = normalize_support_text(str(product.get("product_id", "")))
        if product_name and product_name in normalized:
            return product
        if product_id and product_id in normalized:
            return product
    return None


def is_purchase_proceed_context(previous_reply: str) -> bool:
    normalized = normalize_support_text(previous_reply)
    return (
        ("proceed" in normalized and ("purchase" in normalized or "buy" in normalized))
        or "would you like to proceed" in normalized
        or "to buy it" in normalized
    )


def purchase_confirmation_reply(previous_reply: str) -> str:
    product = product_from_text(previous_reply)
    product_text = f" for {product.get('name')}" if product else ""
    return (
        f"Thank you. I have noted your purchase request{product_text}. "
        "We will continue the further procedure through email, including confirmation, payment, and delivery details."
    )


def clean_agent_reply(reply: str) -> str:
    cleaned = re.sub(r"<function=.*?</function>", "", reply or "", flags=re.DOTALL).strip()
    if cleaned:
        return cleaned
    return "I am sorry. I could not complete that action directly. Please share the required detail, and I will guide you with the next step."


def is_missing_order_id_message(text: str) -> bool:
    normalized = normalize_support_text(text)
    missing_terms = (
        "dont have",
        "don t have",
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
    orders = json.loads(db.get_customer_orders(phone_no)).get("orders", [])
    if not orders:
        return None
    lines = ["No problem. I found these orders linked to your account:"]
    for index, order in enumerate(orders[:5], start=1):
        lines.append(
            f"{index}. {order.get('order_id')} - {order.get('product_name')} - "
            f"{order.get('status')} - expected delivery {order.get('expected_delivery', 'not available')}"
        )
    lines.append("Please reply with the option number or the order ID you want to check.")
    return "\n".join(lines)


def missing_order_id_reply(phone_no: str) -> str:
    known_orders = format_known_orders_for_chat(phone_no)
    if known_orders:
        return known_orders
    return (
        "No problem. I can still help you find the order. "
        "Please share any one detail: registered phone number or email, invoice number, tracking number, "
        "or product name with delivery address pin code."
    )


def product_chat_fast_reply(message: str) -> tuple[str | None, list]:
    result = product_fast_response(message, [])
    if not result.voice_reply:
        return None, []
    return result.chat_message or result.voice_reply, result.products


def create_support_chat_session(phone_no: str = "", identifier: str = "", issue_type: str | None = None, workflow_id: str = "") -> dict:
    lookup_value = identifier or phone_no
    customer_details = db.get_customer_by_identifier(lookup_value) if lookup_value else None
    if customer_details:
        phone_no = customer_details["phone_no"]
    elif not phone_no:
        phone_no = lookup_value or "Unknown"

    name = customer_details["name"] if customer_details else "Customer"
    account_number = customer_details["account_number"] if customer_details else "Unknown"
    issue_type = issue_type or "Unknown Issue - Please ask the user to explain their problem."

    request_id = db.create_support_request(name, phone_no, issue_type)
    stream_id = str(uuid.uuid4())
    initial_state = build_verification_state(
        customer_name=name,
        phone_number=phone_no,
        account_number=account_number,
        customer_identifier=lookup_value,
    ) | {
        "issue_type": issue_type,
        "workflow_id": workflow_id,
        "messages": [],
    }
    chat_sessions[stream_id] = initial_state
    return {
        "request_id": request_id,
        "stream_id": stream_id,
        "phone_no": phone_no,
        "name": name,
        "account_number": account_number,
        "issue_type": issue_type,
        "workflow_id": workflow_id,
    }


def _normalize_server_url(url: str | None) -> str:
    return (url or "").strip().rstrip("/")


def _discover_ngrok_url() -> str:
    try:
        with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return ""

    for tunnel in payload.get("tunnels", []):
        public_url = _normalize_server_url(tunnel.get("public_url", ""))
        if public_url.startswith("https://"):
            return public_url
    return ""


def get_public_server_url() -> str:
    live_ngrok_url = _discover_ngrok_url()
    if live_ngrok_url:
        return live_ngrok_url
    configured_url = _normalize_server_url(os.getenv("SERVER_URL", ""))
    return configured_url


def get_public_url_status() -> dict:
    live_ngrok_url = _discover_ngrok_url()
    configured_url = _normalize_server_url(os.getenv("SERVER_URL", ""))
    effective_url = live_ngrok_url or configured_url
    return {
        "configured_url": configured_url,
        "live_ngrok_url": live_ngrok_url,
        "effective_url": effective_url,
        "ready": bool(effective_url),
    }


async def transcribe_browser_audio(audio_bytes: bytes, content_type: str) -> str:
    deepgram_api_key = os.getenv("DEEPGRAM_API_KEY")
    if not deepgram_api_key:
        raise ValueError("DEEPGRAM_API_KEY environment variable is required.")

    url = (
        "https://api.deepgram.com/v1/listen"
        "?model=nova-2&language=en-IN&smart_format=true&punctuate=true"
    )
    headers = {
        "Authorization": f"Token {deepgram_api_key}",
        "Content-Type": content_type or "application/octet-stream",
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, data=audio_bytes, timeout=aiohttp.ClientTimeout(total=45)) as response:
            payload = await response.json(content_type=None)
            if response.status >= 400:
                raise ValueError(payload.get("err_msg") or payload.get("message") or "Deepgram transcription failed.")

    try:
        return (
            payload["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
        )
    except (KeyError, IndexError, TypeError):
        return ""


async def analyze_uploaded_image(image_bytes: bytes, content_type: str, note: str = "") -> str:
    groq_api_key = os.getenv("GROQ_API_KEY")
    if not groq_api_key:
        return ""

    model = os.getenv("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct")
    image_data = base64.b64encode(image_bytes).decode("ascii")
    catalog_items = db.get_all_products()
    catalog_text = "\n".join(
        f"- {item['product_id']}: {item['name']} ({item['category']})"
        for item in catalog_items
    )
    prompt = (
        "You are helping a customer support agent inspect an uploaded image. "
        "The support team can handle only products from this catalog:\n"
        f"{catalog_text}\n\n"
        "First decide whether the image shows one of the catalog products. "
        "If a product name, brand, model, packaging text, or strong visual clue matches the catalog, include this exact line: "
        "Catalog match: <PRODUCT_ID> - <PRODUCT_NAME>. "
        "If it does not show a catalog product, include this exact line: Catalog match: NONE. "
        "Then describe only support-relevant visible details, including readable text, numbers, document/card type, "
        "error messages, damage, screenshots, or product condition. "
        "Do not claim identity verification or authenticity. "
        "If the image is unclear, say what is unclear. "
        f"Customer note: {note.strip() or 'No note provided.'}"
    )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{content_type or 'image/jpeg'};base64,{image_data}"
                        },
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 350,
    }
    headers = {
        "Authorization": f"Bearer {groq_api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as response:
                data = await response.json(content_type=None)
                if response.status >= 400:
                    logger.warning(f"Groq vision analysis failed: {data}")
                    return ""
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        logger.warning(f"Image analysis failed: {str(e)}")
        return ""


def normalize_catalog_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def identify_catalog_product(image_analysis: str, note: str = "") -> dict | None:
    combined = f"{note or ''} {image_analysis or ''}"
    normalized_combined = normalize_catalog_text(combined)
    products = db.get_all_products()

    catalog_match = re.search(
        r"catalog match:\s*(prd\d{3})\s*-\s*([^\n\r.]+)",
        image_analysis or "",
        flags=re.IGNORECASE,
    )
    if catalog_match:
        product_id = catalog_match.group(1).upper()
        for product in products:
            if product["product_id"].upper() == product_id:
                return product

    for product in products:
        product_id = normalize_catalog_text(product["product_id"])
        product_name = normalize_catalog_text(product["name"])
        if product_id and product_id in normalized_combined:
            return product
        if product_name and product_name in normalized_combined:
            return product

    return None


def frontend_index_response() -> FileResponse | None:
    index_path = os.path.join(FRONTEND_DIST_DIR, "index.html")
    if os.path.isfile(index_path):
        return FileResponse(index_path)
    return None

@app.get("/", response_class=HTMLResponse)
async def index_page(request: Request):
    frontend_response = frontend_index_response()
    if frontend_response:
        return frontend_response
    return templates.TemplateResponse(request=request, name="support_form.html")

@app.get("/support", response_class=HTMLResponse)
async def support_page(request: Request):
    frontend_response = frontend_index_response()
    if frontend_response:
        return frontend_response
    return templates.TemplateResponse(request=request, name="support_form.html")


@app.get("/api/active-workflow")
async def active_workflow():
    workflow = db.get_latest_published_workflow()
    if not workflow:
        return {"workflow_id": "", "name": "", "industry": "", "industry_label": ""}
    config = workflow.get("config") or {}
    return {
        "workflow_id": str(workflow.get("id") or ""),
        "name": workflow.get("name") or "",
        "industry": config.get("industry") or "",
        "industry_label": config.get("industry_label") or workflow.get("name") or "",
    }

@app.get("/favicon.svg")
async def frontend_favicon():
    favicon_path = os.path.join(FRONTEND_DIST_DIR, "favicon.svg")
    if os.path.isfile(favicon_path):
        return FileResponse(favicon_path)
    return JSONResponse(status_code=404, content={"error": "favicon not found"})

@app.get("/customers", response_class=HTMLResponse)
async def customers_page(request: Request):
    frontend_response = frontend_index_response()
    if frontend_response:
        return frontend_response
    return templates.TemplateResponse(request=request, name="customers.html")

class CustomerUpdate(BaseModel):
    name: str
    phone_no: str
    account_number: str
    account_status: str
    current_plan: str
    plan_expiry: str
    email: str = ""
    address: str = ""
    service_type: str = "Prepaid"
    kyc_verified: bool = False
    data_balance: str = "0 GB"
    billing_cycle: str = ""

@app.get("/api/customers")
async def api_get_customers():
    customers = db.get_all_customers()
    return JSONResponse(customers)

@app.post("/api/customers")
async def api_add_customer(customer: CustomerUpdate):
    try:
        customer_id = db.add_customer(customer.dict())
        return JSONResponse({"success": True, "id": customer_id})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)

@app.put("/api/customers/{customer_id}")
async def api_update_customer(customer_id: int, customer: CustomerUpdate):
    try:
        db.update_customer(customer_id, customer.dict())
        return JSONResponse({"success": True})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)

@app.delete("/api/customers/{customer_id}")
async def api_delete_customer(customer_id: int):
    try:
        db.delete_customer(customer_id)
        return JSONResponse({"success": True})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/api/database")
async def api_get_database():
    return JSONResponse(db.get_database_snapshot())

@app.get("/api/agents")
async def api_get_agents():
    # Import agent configurations dynamically
    from graph.agents.supervisor import supervisor_prompt
    from graph.agents.specialists import (
        account_prompt, billing_prompt, general_prompt,
        order_prompt, product_prompt, technical_prompt
    )
    from graph.prompts.verification import verification_prompt as verification_agent_prompt
    import graph.tools as t
    
    # Map tools to names
    def tool_names(tool_list):
        return [tool.name for tool in tool_list]
        
    agents_data = {
        "supervisor": {
            "name": "Supervisor Agent",
            "type": "Router / Intent Analyzer",
            "prompt": supervisor_prompt,
            "tools": []
        },
        "verification": {
            "name": "Verification Agent",
            "type": "Identity Verification / Gatekeeper",
            "prompt": verification_agent_prompt,
            "tools": []
        },
        "technical": {
            "name": "Technical Support Specialist",
            "type": "Specialist",
            "prompt": technical_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        },
        "billing": {
            "name": "Billing Support Specialist",
            "type": "Specialist",
            "prompt": billing_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        },
        "account": {
            "name": "Account Support Specialist",
            "type": "Specialist",
            "prompt": account_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        },
        "product": {
            "name": "Product Support Specialist",
            "type": "Specialist",
            "prompt": product_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        },
        "order": {
            "name": "Order Support Specialist",
            "type": "Specialist",
            "prompt": order_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        },
        "general": {
            "name": "General Support & Ticketing Specialist",
            "type": "Specialist",
            "prompt": general_prompt,
            "tools": ["remember_user_preference", "log_customer_issue"]
        }
    }
    return JSONResponse(agents_data)


@app.get("/api/callback-health")
async def api_callback_health():
    return JSONResponse(get_public_url_status())


@app.post("/api/transcribe-browser-audio")
async def api_transcribe_browser_audio(file: UploadFile = File(...)):
    try:
        audio_bytes = await file.read()
        if not audio_bytes:
            return JSONResponse(status_code=400, content={"error": "No audio data received."})

        transcript = await transcribe_browser_audio(audio_bytes, file.content_type or "application/octet-stream")
        return {"text": transcript}
    except Exception as e:
        logger.error(f"Error transcribing browser audio: {str(e)}")
        return JSONResponse(status_code=500, content={"error": str(e)})


def concise_image_findings(image_analysis: str, max_chars: int = 260) -> str:
    visible_lines = [
        line
        for line in (image_analysis or "").splitlines()
        if not line.strip().lower().startswith("catalog match:")
    ]
    findings = " ".join(" ".join(visible_lines).split())
    if len(findings) <= max_chars:
        return findings
    return findings[:max_chars].rsplit(" ", 1)[0] + "."


def damaged_image_reply(image_analysis: str, ticket_id: str, product: dict | None = None) -> str:
    findings = concise_image_findings(image_analysis)
    product_text = f" for {product['name']}" if product else ""
    if findings:
        return (
            f"Thank you, I have received and checked the uploaded image{product_text}. "
            f"I can see visible product damage: {findings} "
            "I am sorry for the inconvenience. "
            f"I have created a return or replacement support ticket {ticket_id}. "
            "Please keep the product and packaging ready for verification. "
            "Is there anything else I can help you with?"
        )
    return (
        f"Thank you, I have received the uploaded image{product_text}. "
        "I am sorry for the inconvenience with the product. "
        f"I have created a return or replacement support ticket {ticket_id}. "
        "Please keep the product and packaging ready for verification. "
        "Is there anything else I can help you with?"
    )


def uploaded_image_reply(image_analysis: str) -> str:
    findings = concise_image_findings(image_analysis)
    if findings:
        return (
            "Thank you, I have received and checked the uploaded image. "
            f"From the image, I can see this: {findings} "
            "I have added this evidence to the same support case and will continue from here."
        )
    return (
        "Thank you, I have received the uploaded image and added it to the same support case. "
        "Please tell me what you want me to check in this image."
    )


def unsupported_product_image_reply() -> str:
    return (
        "Thank you, I have checked the uploaded image. "
        "I am sorry, but I cannot verify this as one of the products available in our store database. "
        "Please upload an image of the exact product purchased from our store, or share the Order ID so I can check the correct item."
    )


def _workflow_context_for_support(workflow_id: str = "") -> dict:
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
    }


def _is_ecommerce_workflow(workflow_context: dict) -> bool:
    text = f"{workflow_context.get('industry', '')} {workflow_context.get('industry_label', '')}".lower()
    return any(word in text for word in ("ecommerce", "e-commerce", "retail store", "product store"))


def workflow_attachment_reply(industry_label: str, kind: str, image_analysis: str = "", note: str = "") -> str:
    industry = industry_label or "selected workflow"
    lower = industry.lower()
    findings = concise_image_findings(image_analysis, 220) if image_analysis else ""
    evidence = f" I can see: {findings}" if findings else ""
    note_text = f" I also noted your message: {note.strip()}." if note.strip() else ""

    if "legal" in lower:
        if kind == "image":
            return (
                f"I have received the uploaded image and attached it to your {industry} case.{evidence}{note_text} "
                "If this is evidence or a legal document photo, please share the legal area, preferred consultation date/time, and contact number so I can guide the next step."
            )
        return (
            f"I have received the uploaded document and attached it to your {industry} case.{note_text} "
            "Please tell me whether you need document review, drafting, case consultation, or booking with a lawyer."
        )

    if "health" in lower:
        return (
            f"I have received the uploaded {kind} and attached it to your {industry} support case.{evidence}{note_text} "
            "Please tell me whether you need appointment booking, report support, billing help, or department guidance. I can help with process support, not medical diagnosis."
        )

    if "automobile" in lower or "vehicle" in lower:
        return (
            f"I have received the uploaded {kind} and attached it to your {industry} support case.{evidence}{note_text} "
            "Please tell me whether this is for service booking, repair, warranty, spare parts, insurance, or vehicle purchase support."
        )

    return (
        f"I have received the uploaded {kind} and attached it to your {industry} support case.{evidence}{note_text} "
        "Please tell me the action you want me to take with this file, such as checking availability, booking, status, billing, cancellation, or issue resolution."
    )


def catalog_product_acknowledgement(product: dict, image_analysis: str) -> str:
    findings = concise_image_findings(image_analysis)
    if findings:
        return (
            f"Thank you, I have received and checked the image for {product['name']}. "
            f"From the image, I can see this: {findings} "
            "I have added this evidence to the same support case and will continue from here."
        )
    return (
        f"Thank you, I have received the image for {product['name']} and added it to the same support case. "
        "Please tell me what issue you want me to check for this product."
    )


@app.post("/api/chat-attachment")
async def api_chat_attachment(
    stream_id: str = Form(...),
    file: UploadFile = File(...),
    note: str = Form(""),
    notify_voice: bool = Form(False),
    workflow_id: str = Form(""),
):
    try:
        phone_no = db.get_phone_by_stream_id(stream_id)
        selected_workflow_id = _resolve_selected_workflow_id(
            workflow_id or (chat_sessions.get(stream_id) or {}).get("workflow_id") or ""
        )
        workflow_context = _workflow_context_for_support(selected_workflow_id) if selected_workflow_id else {}
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", file.filename or "attachment")
        attachment_id = str(uuid.uuid4())
        upload_dir = os.path.join(os.path.dirname(__file__), "uploads", stream_id)
        os.makedirs(upload_dir, exist_ok=True)
        file_path = os.path.join(upload_dir, f"{attachment_id}_{safe_name}")

        content = await file.read()
        if not content:
            return JSONResponse(status_code=400, content={"error": "No attachment data received."})
        with open(file_path, "wb") as output:
            output.write(content)

        kind = "image" if (file.content_type or "").startswith("image/") else "document"
        image_analysis = ""
        if kind == "image":
            image_analysis = await analyze_uploaded_image(content, file.content_type or "image/jpeg", note)
            matched_product = None if (workflow_context and not _is_ecommerce_workflow(workflow_context)) else identify_catalog_product(image_analysis, note)
        else:
            matched_product = None

        if workflow_context and not _is_ecommerce_workflow(workflow_context):
            industry_label = workflow_context.get("industry_label") or "Selected Workflow"
            context_message = (
                f"Customer uploaded a {kind} in chat for {industry_label}: {safe_name}. "
                f"Content type: {file.content_type or 'unknown'}. "
                f"Saved attachment id: {attachment_id}. "
                f"Customer note: {note.strip() or 'No note provided.'} "
                f"Image analysis: {image_analysis or 'No automatic image analysis was available.'} "
                "Use this only as supporting evidence for the selected workflow/industry. "
                "Do not treat this upload as an ecommerce catalog product unless the selected workflow is ecommerce."
            )
            reply = workflow_attachment_reply(industry_label, kind, image_analysis, note)
            db.save_chat_message(stream_id, phone_no, "user", context_message)
            db.save_chat_message(stream_id, phone_no, "agent", reply)
            if notify_voice:
                db.enqueue_voice_notification(stream_id, phone_no, reply)
            return {
                "status": "success",
                "file_name": safe_name,
                "content_type": file.content_type,
                "attachment_id": attachment_id,
                "image_analysis": image_analysis,
                "context_message": context_message,
                "text": reply,
                "agent": f"{industry_label} Assistant",
                "conversation_complete": False,
            }

        context_message = (
            f"Customer uploaded a {kind} in chat: {safe_name}. "
            f"Content type: {file.content_type or 'unknown'}. "
            f"Saved attachment id: {attachment_id}. "
            f"Customer note: {note.strip() or 'No note provided.'} "
            f"Catalog product match: {matched_product['product_id'] + ' - ' + matched_product['name'] if matched_product else 'None'}. "
            f"Image analysis: {image_analysis or 'No automatic image analysis was available.'} "
            "Use this as supporting context for the ongoing voice/chat support case. "
            "If visual inspection is required, use the image analysis above, acknowledge the upload, and continue with the next troubleshooting or verification step."
        )
        db.save_chat_message(stream_id, phone_no, "user", context_message)

        from graph.workflow import graph
        from graph.intent_router import is_damage_order_issue
        from langchain_core.messages import AIMessage, HumanMessage

        config = {"configurable": {"thread_id": stream_id}}
        current_state = graph.get_state(config)
        state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
        customer_details = db.get_customer_by_phone(phone_no) if phone_no != "Unknown" else None

        if kind == "image" and not matched_product:
            reply = unsupported_product_image_reply()
            graph.update_state(config, {
                "customer_name": state_values.get("customer_name") or (customer_details or {}).get("name", "Customer"),
                "phone_number": phone_no,
                "account_number": state_values.get("account_number") or (customer_details or {}).get("account_number", "Unknown"),
                "issue_type": "Unsupported product image uploaded.",
                "intent": "PRODUCT_SERVICE_ISSUE",
                "sentiment": "CALM",
                "next_agent": "product",
                "is_verified": state_values.get("is_verified", True),
                "verification_status": state_values.get("verification_status", "verified"),
                "verification_action": "continue",
                "messages": [HumanMessage(content=context_message), AIMessage(content=reply)],
            })
            db.save_chat_message(stream_id, phone_no, "agent", reply)
            if notify_voice:
                db.enqueue_voice_notification(stream_id, phone_no, reply)
            return {
                "status": "unsupported_product",
                "file_name": safe_name,
                "content_type": file.content_type,
                "attachment_id": attachment_id,
                "image_analysis": image_analysis,
                "context_message": context_message,
                "text": reply,
                "agent": "Product Agent",
                "conversation_complete": False,
            }

        evidence_text = f"{note} {safe_name} {image_analysis}".strip()
        if kind == "image" and image_analysis and is_damage_order_issue(evidence_text):
            ticket_payload = {
                "summary": "Customer uploaded image evidence for damaged product/order item.",
                "phone_number": phone_no,
                "file_name": safe_name,
                "attachment_id": attachment_id,
                "image_analysis": image_analysis,
                "product_id": matched_product["product_id"] if matched_product else "",
                "product_name": matched_product["name"] if matched_product else "",
                "priority": "HIGH",
            }
            ticket_result = json.loads(db.create_ticket(ticket_payload))
            ticket_id = ticket_result.get("ticket_id", "created")
            reply = damaged_image_reply(image_analysis, ticket_id, matched_product)
            graph.update_state(config, {
                "customer_name": state_values.get("customer_name") or (customer_details or {}).get("name", "Customer"),
                "phone_number": phone_no,
                "account_number": state_values.get("account_number") or (customer_details or {}).get("account_number", "Unknown"),
                "issue_type": "Damaged product image evidence uploaded.",
                "intent": "ORDER_DELIVERY_ISSUE",
                "sentiment": "CALM",
                "next_agent": "order",
                "is_verified": state_values.get("is_verified", True),
                "verification_status": state_values.get("verification_status", "verified"),
                "verification_action": "continue",
                "messages": [HumanMessage(content=context_message), AIMessage(content=reply)],
            })
            db.save_chat_message(stream_id, phone_no, "agent", reply)
            if notify_voice:
                db.enqueue_voice_notification(stream_id, phone_no, reply)
            return {
                "status": "success",
                "file_name": safe_name,
                "content_type": file.content_type,
                "attachment_id": attachment_id,
                "image_analysis": image_analysis,
                "context_message": context_message,
                "text": reply,
                "agent": "Order Agent",
                "conversation_complete": False,
            }

        invoke_payload = {
            "messages": [HumanMessage(content=context_message)],
            "phone_number": phone_no,
            "issue_type": "Customer uploaded supporting evidence in chat.",
            "next_agent": state_values.get("next_agent", "order"),
            "intent": state_values.get("intent", "ORDER_DELIVERY_ISSUE"),
            "sentiment": state_values.get("sentiment", "CALM"),
        }
        if customer_details:
            invoke_payload["customer_name"] = customer_details["name"]
            invoke_payload["account_number"] = customer_details["account_number"]
        if state_values.get("customer_name"):
            invoke_payload["customer_name"] = state_values.get("customer_name")
        if state_values.get("account_number"):
            invoke_payload["account_number"] = state_values.get("account_number")
        if state_values.get("is_verified") is not None:
            invoke_payload["is_verified"] = state_values.get("is_verified")
            invoke_payload["verification_status"] = state_values.get("verification_status", "verified")
            invoke_payload["verification_action"] = "continue" if state_values.get("is_verified") else "wait"

        result = graph.invoke(invoke_payload, config=config)
        last_message = result["messages"][-1]
        reply = last_message.content if hasattr(last_message, "content") else str(last_message)
        if kind == "image" and image_analysis:
            reply = catalog_product_acknowledgement(matched_product, image_analysis)
            graph.update_state(config, {"messages": [AIMessage(content=reply)]})
        agent_id = result.get("next_agent", state_values.get("next_agent", "supervisor"))
        agent_display_names = {
            "verification": "Verification Agent",
            "technical": "Technical Agent",
            "billing": "Billing Agent",
            "account": "Account Agent",
            "product": "Product Agent",
            "order": "Order Agent",
            "general": "General Support Agent",
            "supervisor": "GenericAI Orchestrator",
            "FINISH": "GenericAI",
        }
        display_name = agent_display_names.get(agent_id, "GenericAI")
        db.save_chat_message(stream_id, phone_no, "agent", reply)
        if notify_voice:
            db.enqueue_voice_notification(stream_id, phone_no, reply)

        return {
            "status": "success",
            "file_name": safe_name,
            "content_type": file.content_type,
            "attachment_id": attachment_id,
            "image_analysis": image_analysis,
            "context_message": context_message,
            "text": reply,
            "agent": display_name,
            "conversation_complete": agent_id == "FINISH",
        }
    except Exception as e:
        logger.error(f"Error saving chat attachment: {str(e)}")
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/agents", response_class=HTMLResponse)
async def agents_page(request: Request):
    frontend_response = frontend_index_response()
    if frontend_response:
        return frontend_response
    return templates.TemplateResponse(request=request, name="agents.html")

@app.post("/request-callback")
async def request_callback(
    phone_no: str = Form(...),
    workflow_id: str = Form("")
):
    """Save request to DB and initiate immediate callback via Twilio"""
    try:
        workflow_id = _resolve_selected_workflow_id(workflow_id)
        session = create_support_chat_session(phone_no=phone_no, identifier=phone_no, workflow_id=workflow_id)
        name = session["name"]
        issue_type = session["issue_type"]
        chat_stream_id = session["stream_id"]
        logger.info(f"Saved support request #{session['request_id']} for {name} (Phone + Chat Mode)")

        # 2. Initiate Call via Twilio
        public_url_status = get_public_url_status()
        server_url = public_url_status["effective_url"]
        if not server_url:
            raise ValueError(
                "No live public callback URL is available. Start ngrok and keep it running before placing a call."
            )

        twiml_url = f"{server_url}/twiml"
        if workflow_id:
            twiml_url = f"{twiml_url}?workflow_id={workflow_id}"

        twilio_phone_number = os.getenv("TWILIO_PHONE_NUMBER")
        logger.info(f"Creating outbound call from {twilio_phone_number} to {phone_no}")

        call = twilio_client.calls.create(
            to=phone_no,
            from_=twilio_phone_number,
            url=twiml_url,
            method="POST",
            status_callback=f"{server_url}/call-status",
            status_callback_event=["initiated", "ringing", "answered", "completed"],
            timeout=55,
        )

        call_sid = call.sid
        logger.info(f"Outbound customer care call initiated: {call_sid} to {phone_no}")
        call_status_store[call_sid] = {
            "call_sid": call_sid,
            "status": getattr(call, "status", None) or "queued",
            "error_code": None,
            "error_message": None,
            "sip_response_code": None,
            "duration": None,
            "to": phone_no,
            "from": twilio_phone_number,
            "timestamp": None,
        }

        # Store data needed by the bot, keyed by call SID
        call_data_store[call_sid] = {
            "customer_name": name,
            "phone_no": phone_no,
            "issue_type": issue_type,
            "chat_stream_id": chat_stream_id,
            "workflow_id": workflow_id,
        }

        return {
            "status": "success",
            "message": "Callback initiated. You will receive a call shortly.",
            "call_sid": call_sid,
            "chat_stream_id": chat_stream_id,
            "from": twilio_phone_number,
        }

    except ValueError as e:
        logger.warning(f"Callback request blocked: {str(e)}")
        return JSONResponse(status_code=503, content={"error": str(e)})
    except Exception as e:
        logger.error(f"Error initiating callback: {str(e)}")
        return JSONResponse(status_code=500, content={"error": str(e)})

chat_sessions = {}

class ChatRequestMessage(BaseModel):
    stream_id: str
    message: str
    workflow_id: str = ""


class SessionFormSubmit(BaseModel):
    data: dict
    workflow_id: str = ""


def _format_submitted_form_message(form: dict, submitted_data: dict) -> str:
    title = form.get("title") or "Support Form"
    lines = [f"{title} submitted:"]
    for field in form.get("fields") or []:
        key = field.get("name") or field.get("label") or ""
        label = field.get("label") or key
        value = (submitted_data or {}).get(key, "")
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines)


def _form_received_voice_message(form: dict) -> str:
    form_type = (form or {}).get("form_type") or "request"
    if "admission" in form_type:
        return "I have received your admission form. We will process the next steps through the registered contact details."
    if "appointment" in form_type:
        return "I have received your appointment form. We will continue the confirmation through the registered contact details."
    return "I have received the form in chat. We will process the next steps through the registered contact details."


def _admin_runtime_base_url() -> str:
    return (os.getenv("ADMIN_RUNTIME_URL") or "http://localhost:8766").rstrip("/")


def _resolve_selected_workflow_id(workflow_id: str = "") -> str:
    if workflow_id:
        return workflow_id
    latest = db.get_latest_published_workflow()
    return str(latest["id"]) if latest and latest.get("id") else ""


async def _admin_runtime_post(path: str, *, json_payload: dict | None = None, form_payload: dict | None = None) -> tuple[int, dict]:
    url = f"{_admin_runtime_base_url()}{path}"
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        if json_payload is not None:
            async with session.post(url, json=json_payload) as response:
                try:
                    return response.status, await response.json()
                except Exception:
                    return response.status, {"error": await response.text()}
        async with session.post(url, data=form_payload or {}) as response:
            try:
                return response.status, await response.json()
            except Exception:
                return response.status, {"error": await response.text()}


async def _proxy_workflow_chat(stream_id: str, workflow_id: str, message: str):
    phone_no = db.get_phone_by_stream_id(stream_id)
    if phone_no == "Unknown":
        phone_no = (chat_sessions.get(stream_id) or {}).get("phone_number") or "Unknown"
    if message == "INIT":
        context = _workflow_context_for_support(workflow_id)
        industry = (context.get("industry_label") or context.get("industry") or "support").strip() or "support"
        return {
            "text": f"Hi there, welcome to {industry} support. How can I help you today?",
            "agent": f"{industry} Assistant",
            "conversation_complete": False,
        }
    if message != "INIT":
        try:
            db.save_chat_message(stream_id, phone_no, "user", message)
        except Exception as save_err:
            logger.warning("Could not save proxied workflow user message for {}: {}", stream_id, save_err)
    context = _workflow_context_for_support(workflow_id)
    form_type, form_title, form_fields = selected_workflow_form_kind(context, message)
    if form_type and form_fields:
        try:
            db.create_or_replace_session_form(
                stream_id,
                phone_no,
                workflow_id,
                form_type,
                form_title,
                form_fields,
            )
            reply = selected_workflow_form_handoff_reply(form_type, form_title)
            db.save_chat_message(stream_id, phone_no, "agent", f"{form_title} is ready in chat. Please fill and submit it to continue.")
            return {
                "text": reply,
                "agent": f"{context.get('industry_label') or 'Workflow'} Assistant",
                "conversation_complete": False,
            }
        except Exception as form_err:
            logger.warning("Could not create selected workflow form for {}: {}", stream_id, form_err)
    status, payload = await _admin_runtime_post("/chat", json_payload={
        "session_id": stream_id,
        "stream_id": stream_id,
        "workflow_id": workflow_id,
        "message": message,
    })
    if status >= 400:
        return JSONResponse(status_code=status, content={
            "error": payload.get("error") or payload.get("detail") or "Failed to communicate with the selected workflow."
        })
    reply = (payload.get("text") or "").strip()
    if reply and message != "INIT":
        try:
            db.save_chat_message(stream_id, phone_no, "agent", reply)
        except Exception as save_err:
            logger.warning("Could not save proxied workflow agent message for {}: {}", stream_id, save_err)
    return payload

@app.post("/request-chat")
async def request_chat(
    phone_no: str = Form(""),
    identifier: str = Form(""),
    workflow_id: str = Form("")
):
    """Initiate a web chat session using LangGraph"""
    try:
        workflow_id = _resolve_selected_workflow_id(workflow_id)
        if workflow_id:
            status, payload = await _admin_runtime_post("/request-chat", form_payload={
                "workflow_id": workflow_id,
                "phone": identifier or phone_no,
                "phone_no": phone_no,
            })
            if status >= 400:
                return JSONResponse(status_code=status, content={
                    "error": payload.get("error") or payload.get("detail") or "Failed to create selected workflow session."
                })
            stream_id = payload.get("stream_id") or payload.get("session_id") or (payload.get("session") or {}).get("id")
            if stream_id:
                chat_sessions[stream_id] = {"workflow_id": workflow_id, "phone_number": identifier or phone_no, "messages": []}
            return {"status": "success", "stream_id": stream_id}
        session = create_support_chat_session(phone_no=phone_no, identifier=identifier, workflow_id=workflow_id)
        logger.info(f"Saved support request #{session['request_id']} for {session['name']} (Chat Mode)")
        return {"status": "success", "stream_id": session["stream_id"]}
    except Exception as e:
        logger.error(f"Error initiating chat: {str(e)}")
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.post("/chat")
async def chat_endpoint(request: ChatRequestMessage):
    """Stateless chat endpoint for handling messages directly via LangGraph"""
    stream_id = request.stream_id
    message = request.message
    selected_workflow_id = _resolve_selected_workflow_id(
        request.workflow_id or (chat_sessions.get(stream_id) or {}).get("workflow_id") or ""
    )
    if selected_workflow_id:
        return await _proxy_workflow_chat(stream_id, selected_workflow_id, message)
    
    from graph.workflow import graph
    from graph.intent_router import (
        is_closing_response,
        is_damage_order_issue,
        is_out_of_scope_ecommerce_request,
        out_of_scope_ecommerce_reply,
    )
    from langchain_core.messages import AIMessage, HumanMessage
    
    config = {"configurable": {"thread_id": stream_id}}
    
    try:
        # Check if we have initial state to inject
        if stream_id in chat_sessions:
            state_update = chat_sessions.pop(stream_id)
            phone_no = state_update.get("phone_number", "Unknown")
            current_state = graph.get_state(config)
            state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
            existing_messages = state_values.get("messages", []) or []
            
            if message == "INIT":
                state_update["messages"] = existing_messages
                graph.update_state(config, state_update)
                if state_update.get("is_verified"):
                    greeting = verification_success_prompt(state_update.get("customer_name"))
                    agent_name = "Verification Agent"
                else:
                    greeting = verification_prompt()
                    agent_name = "Verification Agent"
                db.save_chat_message(stream_id, phone_no, "agent", greeting)
                graph.update_state(config, {"messages": [*existing_messages, AIMessage(content=greeting)]})
                return {
                    "text": greeting,
                    "agent": agent_name,
                    "conversation_complete": False,
                }
            else:
                db.save_chat_message(stream_id, phone_no, "user", message)
                if is_out_of_scope_ecommerce_request(message):
                    reply = out_of_scope_ecommerce_reply(message)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "General Support Agent",
                        "conversation_complete": False,
                    }
                if state_update.get("is_verified") and is_missing_order_id_message(message):
                    reply = missing_order_id_reply(phone_no)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "Order Agent",
                        "conversation_complete": False,
                    }
                previous_reply = latest_ai_text(existing_messages)
                if state_update.get("is_verified") and is_positive_confirmation(message) and is_purchase_proceed_context(previous_reply):
                    reply = purchase_confirmation_reply(previous_reply)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "product",
                        "intent": "PRODUCT_SERVICE_ISSUE",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "Product Agent",
                        "conversation_complete": False,
                    }
                if state_update.get("is_verified") and is_acknowledgement_only_message(message):
                    reply = acknowledgement_chat_reply(message)
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "General Support Agent",
                        "conversation_complete": False,
                    }
                if state_update.get("is_verified") and is_closing_response(message):
                    reply = "Thank you."
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "general",
                        "intent": "GENERAL_INQUIRY",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "General Support Agent",
                        "conversation_complete": False,
                    }
                if state_update.get("is_verified") and is_damage_order_issue(message):
                    reply = (
                        "I'm sorry about that. It sounds like the product was received damaged. "
                        "Please upload a clear photo of the damaged product in the chat panel. "
                        "Once I receive it, I will check the image and help you with the replacement or return process in the same case."
                    )
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "order",
                        "intent": "ORDER_DELIVERY_ISSUE",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", reply)
                    return {
                        "text": reply,
                        "agent": "Order Agent",
                        "conversation_complete": False,
                    }
                product_reply, _products = product_chat_fast_reply(message)
                if state_update.get("is_verified") and product_reply:
                    graph.update_state(config, {
                        **state_update,
                        "next_agent": "product",
                        "intent": "PRODUCT_SERVICE_ISSUE",
                        "sentiment": "CALM",
                        "messages": [*existing_messages, HumanMessage(content=message), AIMessage(content=product_reply)],
                    })
                    db.save_chat_message(stream_id, phone_no, "agent", product_reply)
                    return {
                        "text": product_reply,
                        "agent": "Product Agent",
                        "conversation_complete": False,
                    }
                # Pass phone_number explicitly just in case state update dropped it
                state_update["messages"] = [*existing_messages, HumanMessage(content=message)]
                result = graph.invoke(state_update, config=config)
        else:
            # Reliably get phone_no from DB
            phone_no = db.get_phone_by_stream_id(stream_id)
            
            if message == "INIT":
                current_state = graph.get_state(config)
                state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
                if state_values.get("is_verified"):
                    greeting = verification_success_prompt(state_values.get("customer_name"))
                else:
                    greeting = verification_prompt()
                db.save_chat_message(stream_id, phone_no, "agent", greeting)
                return {
                    "text": greeting,
                    "agent": "Verification Agent",
                    "conversation_complete": False,
                }
            
            db.save_chat_message(stream_id, phone_no, "user", message)
            if is_out_of_scope_ecommerce_request(message):
                reply = out_of_scope_ecommerce_reply(message)
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "general",
                    "intent": "GENERAL_INQUIRY",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "General Support Agent",
                    "conversation_complete": False,
                }
            if is_missing_order_id_message(message):
                reply = missing_order_id_reply(phone_no)
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "order",
                    "intent": "ORDER_DELIVERY_ISSUE",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "Order Agent",
                    "conversation_complete": False,
                }
            current_state = graph.get_state(config)
            state_values = current_state.values if current_state and hasattr(current_state, "values") else {}
            previous_reply = latest_ai_text(state_values.get("messages", []))
            if is_positive_confirmation(message) and is_purchase_proceed_context(previous_reply):
                reply = purchase_confirmation_reply(previous_reply)
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "product",
                    "intent": "PRODUCT_SERVICE_ISSUE",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "Product Agent",
                    "conversation_complete": False,
                }
            if is_acknowledgement_only_message(message):
                reply = acknowledgement_chat_reply(message)
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "general",
                    "intent": "GENERAL_INQUIRY",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "General Support Agent",
                    "conversation_complete": False,
                }
            if is_closing_response(message):
                reply = "Thank you."
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "general",
                    "intent": "GENERAL_INQUIRY",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "General Support Agent",
                    "conversation_complete": False,
                }
            if is_damage_order_issue(message):
                reply = (
                    "I'm sorry about that. It sounds like the product was received damaged. "
                    "Please upload a clear photo of the damaged product in the chat panel. "
                    "Once I receive it, I will check the image and help you with the replacement or return process in the same case."
                )
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=reply)],
                    "phone_number": phone_no,
                    "next_agent": "order",
                    "intent": "ORDER_DELIVERY_ISSUE",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", reply)
                return {
                    "text": reply,
                    "agent": "Order Agent",
                    "conversation_complete": False,
                }
            product_reply, _products = product_chat_fast_reply(message)
            if product_reply:
                graph.update_state(config, {
                    "messages": [HumanMessage(content=message), AIMessage(content=product_reply)],
                    "phone_number": phone_no,
                    "next_agent": "product",
                    "intent": "PRODUCT_SERVICE_ISSUE",
                    "sentiment": "CALM",
                })
                db.save_chat_message(stream_id, phone_no, "agent", product_reply)
                return {
                    "text": product_reply,
                    "agent": "Product Agent",
                    "conversation_complete": False,
                }
            
            # Explicitly pass phone_number to the graph payload so it's never lost
            invoke_payload = {
                "messages": [HumanMessage(content=message)],
                "phone_number": phone_no
            }
            # Also get customer name if possible to keep it in state
            customer_details = db.get_customer_by_phone(phone_no) if phone_no != "Unknown" else None
            if customer_details:
                invoke_payload["customer_name"] = customer_details["name"]
                invoke_payload["account_number"] = customer_details["account_number"]
                
            result = graph.invoke(invoke_payload, config=config)
            
        last_message = result["messages"][-1]
        reply = last_message.content if hasattr(last_message, "content") else str(last_message)
        reply = clean_agent_reply(reply)
        
        agent_id = result.get("next_agent", "supervisor")
        agent_display_names = {
            "verification": "Verification Agent",
            "technical": "Technical Agent",
            "billing": "Billing Agent",
            "account": "Account Agent",
            "product": "Product Agent",
            "order": "Order Agent",
            "general": "General Support Agent",
            "supervisor": "GenericAI Orchestrator",
            "FINISH": "GenericAI"
        }
        display_name = agent_display_names.get(agent_id, "GenericAI")
        
        db.save_chat_message(stream_id, phone_no, "agent", reply)
        return {
            "text": reply,
            "agent": display_name,
            "conversation_complete": False,
        }
        
    except Exception as e:
        logger.error(f"Error in LangGraph chat generation: {str(e)}")
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/history/llm")
async def history_llm_page(request: Request):
    """Admin page to view all raw LangGraph checkpoints"""
    conn = sqlite3.connect("langgraph_checkpoints.db")
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT thread_id, checkpoint_id, type, checkpoint, metadata FROM checkpoints ORDER BY thread_id DESC, checkpoint_id DESC LIMIT 100")
        rows = cursor.fetchall()
    except Exception as e:
        rows = []
    finally:
        conn.close()

    # Convert binary data to string representation for safe HTML rendering
    data = []
    for row in rows:
        cp = row['checkpoint']
        meta = row['metadata']
        data.append({
            "thread_id": row["thread_id"],
            "checkpoint_id": row["checkpoint_id"],
            "type": row["type"],
            "checkpoint_preview": repr(cp)[:500] + "..." if cp and len(repr(cp)) > 500 else repr(cp),
            "metadata_preview": repr(meta)[:500] + "..." if meta and len(repr(meta)) > 500 else repr(meta)
        })

    return templates.TemplateResponse(
        request=request,
        name="llm_history.html",
        context={"data": data}
    )

@app.get("/history", response_class=HTMLResponse)
async def history_page(request: Request):
    frontend_response = frontend_index_response()
    if frontend_response:
        return frontend_response
    return templates.TemplateResponse(request=request, name="history.html")

@app.get("/api/history")
async def api_get_history():
    history = db.get_chat_history()
    return JSONResponse(history)

@app.get("/api/chat-session/{stream_id}")
async def api_get_chat_session(stream_id: str):
    """Return messages for one synced voice/chat support session."""
    return JSONResponse(db.get_chat_messages_by_stream_id(stream_id))


@app.get("/api/session-form/{stream_id}")
async def api_get_session_form(stream_id: str, phone_no: str = ""):
    """Return the pending chat form for a synced voice/chat session, if any."""
    form = db.get_pending_session_form(stream_id)
    if not form and phone_no:
        form = db.get_pending_session_form_by_phone(phone_no)
    return JSONResponse({"form": form})


@app.post("/api/session-form/{stream_id}/submit")
async def api_submit_session_form(stream_id: str, form_id: int, payload: SessionFormSubmit):
    """Submit a pending chat form and notify the voice call."""
    form = db.submit_session_form(stream_id, form_id, payload.data or {})
    if not form:
        return JSONResponse(status_code=404, content={"error": "No pending form found for this session."})

    phone_no = form.get("phone_no") or db.get_phone_by_stream_id(stream_id)
    user_message = _format_submitted_form_message(form, payload.data or {})
    agent_reply = _form_received_voice_message(form)
    db.save_chat_message(stream_id, phone_no or "Unknown", "user", user_message)
    db.save_chat_message(stream_id, phone_no or "Unknown", "agent", agent_reply)
    db.enqueue_voice_notification(stream_id, phone_no or "Unknown", agent_reply)
    return JSONResponse({
        "success": True,
        "text": agent_reply,
        "agent": "Voice Bot",
        "conversation_complete": False,
        "form": form,
    })


@app.api_route("/twiml", methods=["GET", "POST"])
async def get_twiml(request: Request):
    """Return TwiML for outbound calls"""
    form_data = await request.form()
    call_sid = form_data.get("CallSid")
    call_status = form_data.get("CallStatus")
    workflow_id = request.query_params.get("workflow_id") or ""
    logger.info(f"Serving TwiML for outbound call, CallSid: {call_sid}, Status: {call_status}")

    public_base = get_public_server_url()
    if not public_base:
        public_base = str(request.base_url).strip().rstrip("/")
    websocket_url = public_base.replace("https://", "wss://").replace("http://", "ws://")

    twiml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Connect>
        <Stream url="{websocket_url}/ws">
            <Parameter name="workflow_id" value="{workflow_id}"/>
        </Stream>
    </Connect>
    <Pause length="40"/>
</Response>"""

    return HTMLResponse(content=twiml_content, media_type="application/xml")

@app.post("/call-status")
async def call_status_callback(request: Request):
    """Receive status callbacks from Twilio for debugging"""
    form_data = await request.form()
    call_sid = form_data.get("CallSid")
    call_status = form_data.get("CallStatus")
    error_code = form_data.get("ErrorCode")
    error_msg = form_data.get("ErrorMessage") 
    sip_response_code = form_data.get("SipResponseCode")
    duration = form_data.get("Duration") or form_data.get("CallDuration")
    status_update = {
        "call_sid": call_sid,
        "status": call_status,
        "error_code": error_code,
        "error_message": error_msg,
        "sip_response_code": sip_response_code,
        "duration": duration,
        "to": form_data.get("To"),
        "from": form_data.get("From"),
        "timestamp": form_data.get("Timestamp"),
    }
    if call_sid:
        call_status_store[call_sid] = status_update
    logger.info(
        "Call Status Update - SID: {}, Status: {}, SIP: {}, Duration: {}, Error: {} {}",
        call_sid,
        call_status,
        sip_response_code,
        duration,
        error_code,
        error_msg,
    )
    return {"received": True}

@app.get("/call-status/{call_sid}")
async def get_call_status(call_sid: str):
    """Return the latest Twilio status callback received for a call."""
    status = call_status_store.get(call_sid)
    if not status:
        try:
            call = twilio_client.calls(call_sid).fetch()
            status = {
                "call_sid": call.sid,
                "status": call.status,
                "error_code": getattr(call, "error_code", None),
                "error_message": None,
                "sip_response_code": None,
                "duration": call.duration,
                "to": call.to,
                "from": call._from,
                "timestamp": str(call.date_updated or call.date_created),
            }
            call_status_store[call_sid] = status
        except Exception as e:
            logger.warning(f"Unable to fetch Twilio call status for {call_sid}: {e}")
            return {
                "call_sid": call_sid,
                "status": "pending",
                "error_code": None,
                "error_message": "Waiting for Twilio status callback.",
                "sip_response_code": None,
                "duration": None,
                "to": None,
                "from": None,
                "timestamp": None,
            }
    return status


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """Handle WebSocket connections from Twilio media streams"""
    await websocket.accept()
    logger.info("WebSocket connection accepted.")

    call_control_id = None
    try:
        # Twilio sends a connected event followed by a start event
        await websocket.receive_text()
        start_message = await websocket.receive_text()

        start_data = json.loads(start_message)

        # Extract stream ID and call SID from the start message
        stream_id = start_data["start"]["streamSid"]
        call_sid = start_data["start"]["callSid"]
        custom_parameters = start_data["start"].get("customParameters", {}) or {}

        # Try to extract call_control_id if available in custom parameters
        call_control_id = custom_parameters.get("call_control_id", call_sid)

        call_info = call_data_store.pop(call_sid, None)
        if not call_info:
            logger.warning(f"No call data found for CallSid: {call_sid}. Using default values.")
            call_info = {"customer_name": "Customer", "phone_no": "", "issue_type": "General"}
        if custom_parameters.get("workflow_id") and not call_info.get("workflow_id"):
            call_info["workflow_id"] = custom_parameters.get("workflow_id")

        customer_name = call_info.get("customer_name", "Customer")
        phone_no = call_info.get("phone_no", "")
        issue_type = call_info.get("issue_type", "General")
        chat_stream_id = call_info.get("chat_stream_id")
        workflow_id = call_info.get("workflow_id") or ""
        
        # Pre-fetch customer details based on phone number
        customer_details = db.get_customer_by_phone(phone_no) if phone_no else None
        account_number = customer_details["account_number"] if customer_details else "Unknown"

        testing = getattr(app.state, "testing", False)

        await run_bot(
            websocket,
            stream_id,
            testing,
            customer_name,
            issue_type,
            phone_no,
            account_number,
            call_control_id=call_control_id,
            graph_thread_id=chat_stream_id,
            workflow_id=workflow_id,
        )

    except Exception as e:
        logger.error(f"Error in WebSocket endpoint for call {call_control_id}: {str(e)}")
        try:
            await websocket.close(code=1011)
        except RuntimeError:
            logger.debug("WebSocket for call {} was already closed.", call_control_id)

@app.websocket("/web-chat")
async def web_chat_endpoint(websocket: WebSocket):
    """Handle WebSocket connections for the browser-based text chat"""
    await websocket.accept()
    logger.info("Web Chat WebSocket connection accepted.")

    try:
        stream_id = websocket.query_params.get("stream_id")
        if not stream_id:
            logger.error("No stream_id provided for web chat")
            await websocket.close(code=1008)
            return

        call_info = call_data_store.pop(stream_id, None)
        if not call_info:
            logger.warning(f"No call data found for stream_id: {stream_id}. Using default values.")
            call_info = {"customer_name": "Customer", "phone_no": "", "issue_type": "General"}

        customer_name = call_info.get("customer_name", "Customer")
        phone_no = call_info.get("phone_no", "")
        issue_type = call_info.get("issue_type", "General")
        
        customer_details = db.get_customer_by_phone(phone_no) if phone_no else None
        account_number = customer_details["account_number"] if customer_details else "Unknown"

        testing = getattr(app.state, "testing", False)
        
        await run_text_bot(
            websocket,
            stream_id,
            testing,
            customer_name,
            issue_type,
            phone_no,
            account_number
        )

    except Exception as e:
        logger.error(f"Error in Web Chat endpoint for stream {stream_id}: {str(e)}")
        await websocket.close(code=1011)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipecat Twilio Outbound Call Server")
    parser.add_argument("-t", "--test", action="store_true", default=False)
    args, _ = parser.parse_known_args()

    app.state.testing = args.test

    required_vars = [
        "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER", "SERVER_URL",
        "GROQ_API_KEY", "DEEPGRAM_API_KEY"
    ]

    missing_vars = [var for var in required_vars if not os.getenv(var)]
    if missing_vars:
        logger.error(f"Missing required environment variables: {missing_vars}")
        exit(1)

    logger.info("Deepgram TTS voice: {}", os.getenv("DEEPGRAM_TTS_VOICE", "aura-2-helena-en"))

    uvicorn.run("server:app", host="0.0.0.0", port=8765, reload=True)

