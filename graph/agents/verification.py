from __future__ import annotations

from langchain_core.messages import AIMessage

from graph.state import TelecomState
from verification import (
    is_identifier_message,
    resolve_customer,
    verification_prompt,
    verification_retry_prompt,
    verification_success_prompt,
)


def _latest_user_text(state: TelecomState) -> str:
    for message in reversed(state.get("messages", [])):
        if getattr(message, "type", "") == "human":
            return message.content.strip()
    return ""


def verification_node(state: TelecomState):
    if state.get("is_verified"):
        return {
            "verification_status": "verified",
            "verification_action": "continue",
        }

    latest_text = _latest_user_text(state)
    if not latest_text:
        return {
            "next_agent": "verification",
            "verification_status": "pending",
            "verification_action": "wait",
            "messages": [AIMessage(content=verification_prompt())],
        }

    seeded_customer, seeded_identifier = resolve_customer(
        identifier=state.get("customer_identifier", ""),
        phone_number=state.get("phone_number", ""),
        account_number=state.get("account_number", ""),
    )
    if seeded_customer and not is_identifier_message(latest_text):
        return {
            "customer_name": seeded_customer["name"],
            "phone_number": seeded_customer["phone_no"],
            "account_number": seeded_customer["account_number"],
            "customer_identifier": seeded_identifier or state.get("customer_identifier", ""),
            "is_verified": True,
            "verification_status": "verified",
            "verification_action": "continue",
        }

    if is_identifier_message(latest_text):
        customer, matched_identifier = resolve_customer(identifier=latest_text)
        if customer:
            return {
                "customer_name": customer["name"],
                "phone_number": customer["phone_no"],
                "account_number": customer["account_number"],
                "customer_identifier": matched_identifier or latest_text,
                "is_verified": True,
                "next_agent": "verification",
                "verification_status": "verified",
                "verification_action": "wait",
                "messages": [AIMessage(content=verification_success_prompt(customer["name"]))],
            }
        return {
            "next_agent": "verification",
            "verification_status": "failed",
            "verification_action": "wait",
            "messages": [AIMessage(content=verification_retry_prompt())],
        }

    return {
        "next_agent": "verification",
        "verification_status": "pending",
        "verification_action": "wait",
        "messages": [AIMessage(content=verification_prompt())],
    }
