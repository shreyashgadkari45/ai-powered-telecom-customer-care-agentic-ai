from __future__ import annotations

import json
import os
import re

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq


AVAILABLE_TOOL_GROUPS = (
    "memory",
    "account",
    "ticketing",
    "ecommerce",
)


PROMPT_FACTORY_SYSTEM = """You create production-ready specialist agent configs for a voice/chat ecommerce customer support platform.
Return strict JSON only. Do not include markdown, comments, or extra text.
The config must be ecommerce-domain-specific, tool-aware, concise, and safe for spoken responses.
The specialist prompt must cover behavior, supported issue types, request handling, sentiment handling, tool usage, escalation, and response style.
The live bot is voice-first, so responses should be professional, brief, empathetic, and action-oriented.
The agent should solve issues in-session when possible, ask one focused follow-up question when information is missing, and escalate only when needed.
Never create telecom, network, SIM, broadband, router, fiber, or appliance-repair behavior unless the admin explicitly builds an ecommerce product/order support workflow for an item sold by the store.
Prompts must tell agents to recommend only products from the store database and never suggest other websites, marketplaces, local stores, or competitors."""


def _get_prompt_llm():
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is required to draft agent prompts.")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    return ChatGroq(model=model, temperature=0, max_tokens=1200)


def _extract_json_object(text: str) -> dict:
    text = text.strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return {}
    data = json.loads(match.group(0))
    return data if isinstance(data, dict) else {}


def _coerce_string_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def draft_agent_spec(
    *,
    agent_name: str,
    topic: str,
    responsibilities: str,
    tool_groups: list[str] | None = None,
    business_rules: str = "",
    tone: str = "professional, brief, empathetic, voice-friendly",
) -> dict:
    """Draft a complete custom_agents.json entry for a new specialist agent.

    This is intended for setup/admin time, not inside live phone-call turns.
    Review the returned JSON before saving it to graph/custom_agents.json.
    """
    requested_groups = tool_groups or ["memory", "ticketing"]
    allowed_groups = [group for group in requested_groups if group in AVAILABLE_TOOL_GROUPS]
    if not allowed_groups:
        allowed_groups = ["memory", "ticketing"]

    llm = _get_prompt_llm()
    user_prompt = (
        f"Agent route name: {agent_name}\n"
        f"Topic/domain: {topic}\n"
        f"Responsibilities: {responsibilities}\n"
        f"Requested tool groups: {', '.join(allowed_groups)}\n"
        f"Available tool groups: {', '.join(AVAILABLE_TOOL_GROUPS)}\n"
        f"Business rules: {business_rules or 'Use normal customer-support best practices.'}\n"
        f"Tone: {tone}\n\n"
        "Return a JSON object with exactly these keys:\n"
        "name: lowercase route name using letters, numbers, and underscores only.\n"
        "description: one sentence used by the supervisor router.\n"
        "intent: uppercase intent label.\n"
        "prompt: complete specialist system prompt covering supported issues, behavior, request flow, sentiment, tools, escalation, and response style.\n"
        "tool_groups: array using only the requested tool groups unless another available group is clearly necessary.\n"
        "keywords: 10 to 20 routing phrases customers may say for this topic.\n"
        "request_keywords: 5 to 12 phrases that mean the customer wants an action, purchase, application, change, cancellation, activation, or setup.\n"
        "response_guidelines: 5 to 8 short rules for live voice replies.\n"
    )
    response = llm.invoke([
        SystemMessage(content=PROMPT_FACTORY_SYSTEM),
        HumanMessage(content=user_prompt),
    ])
    data = _extract_json_object(str(response.content))
    if not data:
        raise ValueError("The LLM did not return valid JSON for the agent spec.")

    name = re.sub(r"[^a-z0-9_]+", "_", str(data.get("name") or agent_name).strip().lower()).strip("_")
    data["name"] = name or "custom_agent"
    data["description"] = str(data.get("description") or f"Handles {topic} support requests.").strip()
    data["intent"] = str(data.get("intent") or f"{data['name'].upper()}_ISSUE").strip().upper()
    data["prompt"] = str(data.get("prompt") or "").strip()
    data["tool_groups"] = [
        group for group in _coerce_string_list(data.get("tool_groups")) if group in AVAILABLE_TOOL_GROUPS
    ] or allowed_groups
    data["keywords"] = _coerce_string_list(data.get("keywords"))
    data["request_keywords"] = _coerce_string_list(data.get("request_keywords"))
    data["response_guidelines"] = _coerce_string_list(data.get("response_guidelines"))

    if not data["prompt"]:
        raise ValueError("The LLM returned JSON but did not include a specialist prompt.")
    return data


def draft_agent_prompt(
    *,
    agent_name: str,
    topic: str,
    responsibilities: str,
    tool_names: list[str],
    business_rules: str = "",
    tone: str = "professional, brief, empathetic, voice-friendly",
) -> str:
    """Draft only the reusable prompt for a new specialist agent.

    This is intended for setup/admin time, not inside live phone-call turns.
    Save and review the returned prompt before adding it to custom_agents.json.
    """
    spec = draft_agent_spec(
        agent_name=agent_name,
        topic=topic,
        responsibilities=responsibilities,
        tool_groups=tool_names,
        business_rules=business_rules,
        tone=tone,
    )
    return spec["prompt"]
