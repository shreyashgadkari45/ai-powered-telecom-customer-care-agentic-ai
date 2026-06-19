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
            "amount", "price", "subscription charge", "txn",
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
            "activate", "upgrade", "downgrade", "subscription",
            "membership", "package", "benefit", "offer", "smartwatch",
            "headphones", "shoes", "speaker", "phone", "under",
            "battery life", "bluetooth calling", "suggest", "recommend",
            "new product", "buy product", "buy a product", "buy new product",
        ),
    },
    "order": {
        "intent": "ORDER_DELIVERY_ISSUE",
        "keywords": (
            "order", "delivery", "shipment", "tracking", "delayed",
            "not delivered", "return", "replacement", "exchange",
            "pickup", "cancel order", "wrong item", "damaged item",
            "replace", "cancel product", "cancel my product",
            "replace product", "replace my product",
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

ISSUE_CLOSING_KEYWORDS = (
    "no",
    "no issue",
    "no issues",
    "no problem",
    "no problems",
    "no other issue",
    "no other issues",
    "nothing else",
    "nothing more",
    "that's all",
    "that is all",
    "no its fine",
    "no it's fine",
    "its fine",
    "it's fine",
    "all good",
    "everything is fine",
    "i dont have",
    "i don't have",
    "i dont have any issue",
    "i don't have any issue",
    "i dont have any other issue",
    "i don't have any other issue",
    "i have no issue",
    "i have no issues",
    "thank you",
    "thanks",
    "thanks sir",
    "thank you sir",
)

PRODUCT_REQUEST_KEYWORDS = (
    "buy",
    "purchase",
    "want to buy",
    "wanted to buy",
    "wnated to buy",
    "need to buy",
    "buy a new product",
    "buy new product",
    "new product",
    "get a new sim",
    "new sim",
    "new connection",
    "take a new connection",
    "apply for a new connection",
    "esim activation",
    "want a new plan",
    "need a new plan",
)

DAMAGE_ORDER_KEYWORDS = (
    "damaged",
    "damage",
    "damage product",
    "damaged product",
    "damaged parcel",
    "damaged package",
    "damaged delivery",
    "broken",
    "break",
    "broke",
    "not working after delivery",
    "cracked",
    "scratch",
    "scratched",
    "dent",
    "dented",
    "defective",
    "faulty",
    "torn",
    "leaking",
    "shattered",
    "wrong product",
    "wrong item",
    "bad condition",
    "received damage",
    "received damaged",
    "received broken",
    "item not good",
    "product not good",
    "product damaged",
    "item damaged",
)

TRACKING_KEYWORDS = (
    "track my order",
    "track order",
    "tracking",
    "where is my order",
    "order status",
)

ORDER_ACTION_KEYWORDS = (
    "cancel",
    "cancellation",
    "cancelation",
    "replace",
    "replacement",
    "exchange",
    "return",
)

ORDER_OBJECT_KEYWORDS = (
    "order",
    "product",
    "item",
    "parcel",
    "package",
)


def normalize_issue_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9+]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_closing_response(text: str) -> bool:
    normalized = normalize_issue_text(text)
    if not normalized:
        return False
    if " but " in f" {normalized} " or " however " in f" {normalized} ":
        return False
    normalized_keywords = tuple(normalize_issue_text(keyword) for keyword in ISSUE_CLOSING_KEYWORDS)
    return (
        normalized in normalized_keywords
        or any(keyword in normalized for keyword in normalized_keywords if len(keyword.split()) > 1)
    )


def is_damage_order_issue(text: str) -> bool:
    normalized = normalize_issue_text(text)
    if not normalized:
        return False
    return any(keyword in normalized for keyword in DAMAGE_ORDER_KEYWORDS)


def classify_issue(text: str):
    normalized = normalize_issue_text(text)
    if not normalized:
        return None

    if re.fullmatch(r"ord[0-9]{4,}", normalized):
        return {
            "intent": "ORDER_DELIVERY_ISSUE",
            "sentiment": "CALM",
            "next_agent": "order",
        }

    if re.fullmatch(r"txn[0-9]{4,}", normalized):
        return {
            "intent": "BILLING_ISSUE",
            "sentiment": "CALM",
            "next_agent": "billing",
        }

    if any(action in normalized for action in ORDER_ACTION_KEYWORDS) and any(obj in normalized for obj in ORDER_OBJECT_KEYWORDS):
        return {
            "intent": "ORDER_DELIVERY_ISSUE",
            "sentiment": "CALM",
            "next_agent": "order",
        }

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

    if any(keyword in normalized for keyword in DAMAGE_ORDER_KEYWORDS + TRACKING_KEYWORDS):
        return {
            "intent": "ORDER_DELIVERY_ISSUE",
            "sentiment": "CALM",
            "next_agent": "order",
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
