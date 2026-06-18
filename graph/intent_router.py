import re


INTENT_ROUTES = {
    "technical": {
        "intent": "TECHNICAL_ISSUE",
        "keywords": (
            "technical", "tech", "not working", "error", "bug", "crash",
            "slow", "internet", "wifi", "router", "signal", "network",
            "app", "website", "login page", "device", "connection",
            "call drop", "call dropping", "no service", "cannot open",
            "can't open", "failed to load", "system issue",
        ),
    },
    "billing": {
        "intent": "BILLING_ISSUE",
        "keywords": (
            "bill", "billing", "charged", "deducted", "invoice",
            "usage charge", "extra charge", "wrong charge", "amount deducted",
            "payment", "transaction", "refund", "paid", "money",
            "amount", "price", "subscription charge",
        ),
    },
    "account": {
        "intent": "ACCOUNT_ISSUE",
        "keywords": (
            "account", "profile", "password", "login", "sign in",
            "signin", "blocked account", "account blocked", "inactive",
            "verification", "kyc", "email change", "phone number change",
            "update details", "cannot login", "can't login",
        ),
    },
    "product": {
        "intent": "PRODUCT_SERVICE_ISSUE",
        "keywords": (
            "product", "service", "plan", "feature", "activation",
            "activate", "cancel", "upgrade", "downgrade", "subscription",
            "membership", "package", "benefit", "offer",
        ),
    },
    "order": {
        "intent": "ORDER_DELIVERY_ISSUE",
        "keywords": (
            "order", "delivery", "shipment", "tracking", "delayed",
            "not delivered", "return", "replacement", "exchange",
            "pickup", "cancel order", "wrong item", "damaged item",
        ),
    },
}

GREETING_KEYWORDS = (
    "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
)

ACKNOWLEDGEMENT_KEYWORDS = (
    "ok", "okay", "kk", "alright", "fine", "got it", "understood",
    "thanks", "thank you", "thanks sir", "thank you sir", "bye", "goodbye",
)

PRODUCT_REQUEST_KEYWORDS = (
    "buy",
    "purchase",
    "want to buy",
    "need to buy",
    "get a new sim",
    "new sim",
    "new connection",
    "take a new connection",
    "apply for a new connection",
    "esim activation",
    "want a new plan",
    "need a new plan",
)


def normalize_issue_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9+]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def classify_issue(text: str):
    normalized = normalize_issue_text(text)
    if not normalized:
        return None

    if normalized in GREETING_KEYWORDS:
        return {
            "intent": "GENERAL_INQUIRY",
            "sentiment": "CALM",
            "next_agent": "general",
        }

    if normalized in ACKNOWLEDGEMENT_KEYWORDS:
        return {
            "intent": "GENERAL_INQUIRY",
            "sentiment": "CALM",
            "next_agent": "general",
        }

    if any(keyword in normalized for keyword in PRODUCT_REQUEST_KEYWORDS):
        return {
            "intent": "PRODUCT_SERVICE_ISSUE",
            "sentiment": "CALM",
            "next_agent": "product",
        }

    for agent, data in INTENT_ROUTES.items():
        if any(keyword in normalized for keyword in data["keywords"]):
            return {
                "intent": data["intent"],
                "sentiment": "CALM",
                "next_agent": agent,
            }

    if len(normalized.split()) <= 4:
        return {
            "intent": "GENERAL_INQUIRY",
            "sentiment": "CONFUSED",
            "next_agent": "general",
        }
    return None
