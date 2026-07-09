from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from graph.prompts import (
    account_prompt,
    billing_prompt,
    general_prompt,
    order_prompt,
    product_prompt,
    technical_prompt,
)


@dataclass(frozen=True)
class AgentSpec:
    name: str
    description: str
    intent: str
    prompt: str
    tool_groups: tuple[str, ...]
    keywords: tuple[str, ...]
    request_keywords: tuple[str, ...] = ()
    response_guidelines: tuple[str, ...] = ()


DEFAULT_AGENT_SPECS: tuple[AgentSpec, ...] = (
    AgentSpec(
        name="technical",
        description="Handles ecommerce website, app, checkout, login page, catalog, cart, and payment-page technical issues.",
        intent="TECHNICAL_ISSUE",
        prompt=technical_prompt,
        tool_groups=("memory", "ticketing"),
        keywords=(
            "technical", "tech", "not working", "error", "bug", "crash",
            "slow", "app", "website", "login page", "checkout", "cart",
            "payment page", "catalog", "cannot open",
            "can't open", "failed to load", "system issue",
        ),
    ),
    AgentSpec(
        name="billing",
        description="Handles bills, payments, charges, deductions, refunds, invoices, and ecommerce payment problems.",
        intent="BILLING_ISSUE",
        prompt=billing_prompt,
        tool_groups=("memory", "ecommerce"),
        keywords=(
            "bill", "billing", "charged", "deducted", "invoice",
            "usage charge", "extra charge", "wrong charge", "amount deducted",
            "payment", "transaction", "refund", "paid", "money",
            "amount", "price", "subscription charge", "txn",
        ),
    ),
    AgentSpec(
        name="account",
        description="Handles account status, profile, login, password, verification, KYC, and account updates.",
        intent="ACCOUNT_ISSUE",
        prompt=account_prompt,
        tool_groups=("memory", "account"),
        keywords=(
            "account", "profile", "password", "login", "sign in",
            "signin", "blocked account", "account blocked", "inactive",
            "verification", "kyc", "email change", "phone number change",
            "update details", "cannot login", "can't login",
        ),
    ),
    AgentSpec(
        name="product",
        description="Handles product/service questions, recommendations, comparisons, plans, features, activation, and product requests.",
        intent="PRODUCT_SERVICE_ISSUE",
        prompt=product_prompt,
        tool_groups=("memory", "account", "ticketing", "ecommerce"),
        keywords=(
            "product", "feature", "offer", "smartwatch",
            "headphones", "shoes", "speaker", "phone", "under",
            "battery life", "bluetooth calling", "suggest", "recommend",
            "new product", "buy product", "buy a product", "buy new product",
            "discount", "coupon", "promo", "offer", "deal", "cheaper",
            "best price", "cashback", "emi", "installment",
        ),
        request_keywords=(
            "buy", "purchase", "want to buy", "need to buy", "want a new",
            "need a new", "looking for", "book", "offer details",
            "discount", "coupon", "best price", "cheaper", "emi",
        ),
    ),
    AgentSpec(
        name="order",
        description="Handles order tracking, delivery, cancellation, return, replacement, damaged item, wrong item, and shipment issues.",
        intent="ORDER_DELIVERY_ISSUE",
        prompt=order_prompt,
        tool_groups=("memory", "ticketing", "ecommerce"),
        keywords=(
            "order", "delivery", "shipment", "tracking", "delayed",
            "not delivered", "return", "replacement", "exchange",
            "pickup", "cancel order", "wrong item", "damaged item",
            "replace", "cancel product", "cancel my product",
            "replace product", "replace my product",
        ),
        request_keywords=("replace", "replacement", "exchange", "return", "cancel", "track"),
    ),
    AgentSpec(
        name="general",
        description="Handles greetings, unclear requests, service experience questions, and safe fallback support.",
        intent="GENERAL_INQUIRY",
        prompt=general_prompt,
        tool_groups=("memory", "account", "ticketing", "ecommerce"),
        keywords=(),
    ),
)


CUSTOM_AGENTS_FILE = Path(__file__).with_name("custom_agents.json")


def _load_custom_agent_specs() -> tuple[AgentSpec, ...]:
    if not CUSTOM_AGENTS_FILE.exists():
        return ()

    with CUSTOM_AGENTS_FILE.open("r", encoding="utf-8") as file:
        rows = json.load(file)

    specs = []
    for row in rows:
        specs.append(
            AgentSpec(
                name=row["name"],
                description=row.get("description", ""),
                intent=row.get("intent", "GENERAL_INQUIRY"),
                prompt=row["prompt"],
                tool_groups=tuple(row.get("tool_groups", ("memory", "ticketing"))),
                keywords=tuple(row.get("keywords", ())),
                request_keywords=tuple(row.get("request_keywords", ())),
                response_guidelines=tuple(row.get("response_guidelines", ())),
            )
        )
    return tuple(specs)


def get_agent_specs() -> dict[str, AgentSpec]:
    specs = {spec.name: spec for spec in DEFAULT_AGENT_SPECS}
    specs.update({spec.name: spec for spec in _load_custom_agent_specs()})
    return specs


def get_agent_spec(name: str | None) -> AgentSpec | None:
    if not name:
        return None
    return get_agent_specs().get(name)


def get_agent_names(include_general: bool = True) -> tuple[str, ...]:
    names = tuple(get_agent_specs().keys())
    if include_general:
        return names
    return tuple(name for name in names if name != "general")


def build_supervisor_agent_list() -> str:
    return "\n".join(
        f"- {spec.name}: {spec.description}"
        for spec in get_agent_specs().values()
    )
