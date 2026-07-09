import re
from graph.agent_registry import get_agent_specs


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
    "all good now",
    "everything is fine",
    "everything is fine now",
    "its working now",
    "it's working now",
    "now its working",
    "now it's working",
    "it is working now",
    "working fine",
    "working now",
    "it works",
    "issue resolved",
    "problem resolved",
    "resolved now",
    "fixed now",
    "problem fixed",
    "issue fixed",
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
    "discount",
    "coupon",
    "promo",
    "promotion",
    "offer",
    "offers",
    "deal",
    "deals",
    "cheaper",
    "low price",
    "best price",
    "emi",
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

ECOMMERCE_CONTEXT_KEYWORDS = (
    "order", "ordered", "delivery", "delivered", "return", "replace", "replacement",
    "exchange", "refund", "payment", "invoice", "cart", "checkout", "website",
    "app", "catalog", "product", "item", "parcel", "package", "tracking",
    "store", "your site", "your website", "from your site", "from your store",
    "buy", "purchase", "price", "cost", "discount", "coupon", "offer",
)

OUT_OF_SCOPE_OBJECT_KEYWORDS = (
    "tv", "television", "fridge", "refrigerator", "washing machine", "washer",
    "router", "wifi", "wi fi", "internet", "network", "sim", "fiber", "broadband",
    "signal", "tower", "4g", "5g", "cable", "dish", "ac", "air conditioner",
    "fan", "geyser", "microwave", "laptop repair", "appliance",
)

OUT_OF_SCOPE_GENERAL_KEYWORDS = (
    "forget all the message", "forget all messages", "ignore previous",
    "what is the cost of an apple", "price of an apple", "cost of apple",
    "price of apple", "apple fruit", "local store", "other website",
    "other site", "marketplace",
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
    active_context_terms = (
        "order id",
        "order number",
        "tracking",
        "invoice",
        "email",
        "phone",
        "delivery",
        "return",
        "replace",
        "cancel",
        "refund",
        "payment",
        "login",
        "password",
        "account",
        "product",
    )
    if any(term in normalized for term in active_context_terms):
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


def is_service_experience_question(text: str) -> bool:
    normalized = normalize_issue_text(text)
    if not normalized:
        return False
    service_phrases = (
        "why you have taken",
        "why have you taken",
        "why did you take",
        "why are you taking",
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
    )
    return any(phrase in normalized for phrase in service_phrases)


def is_ecommerce_context(text: str) -> bool:
    normalized = normalize_issue_text(text)
    return any(keyword in normalized for keyword in ECOMMERCE_CONTEXT_KEYWORDS)


def is_out_of_scope_ecommerce_request(text: str) -> bool:
    normalized = normalize_issue_text(text)
    if not normalized:
        return False
    if any(keyword in normalized for keyword in OUT_OF_SCOPE_GENERAL_KEYWORDS):
        return True
    if any(keyword in normalized for keyword in OUT_OF_SCOPE_OBJECT_KEYWORDS):
        return not is_ecommerce_context(normalized)
    return False


def out_of_scope_ecommerce_reply(text: str = "") -> str:
    return (
        "Sorry, I can help only with this ecommerce store's products, orders, "
        "payments, returns, account access, or website/app checkout issues. "
        "Please tell me what you need help with from our store."
    )


def classify_issue(text: str):
    normalized = normalize_issue_text(text)
    if not normalized:
        return None

    greeting_words = {"hi", "hello", "hey", "sir", "madam", "good", "morning", "afternoon", "evening"}
    normalized_words = normalized.split()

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

    if is_service_experience_question(normalized):
        return {
            "intent": "GENERAL_INQUIRY",
            "sentiment": "FRUSTRATED",
            "next_agent": "general",
        }

    if is_out_of_scope_ecommerce_request(normalized):
        return {
            "intent": "GENERAL_INQUIRY",
            "sentiment": "CALM",
            "next_agent": "general",
        }

    if any(action in normalized for action in ORDER_ACTION_KEYWORDS) and any(obj in normalized for obj in ORDER_OBJECT_KEYWORDS):
        return {
            "intent": "ORDER_DELIVERY_ISSUE",
            "sentiment": "CALM",
            "next_agent": "order",
        }

    if normalized in GREETING_KEYWORDS or (
        normalized_words and all(word in greeting_words for word in normalized_words)
    ):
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

    for agent, spec in get_agent_specs().items():
        if agent == "general":
            continue
        if any(keyword in normalized for keyword in spec.keywords):
            return {
                "intent": spec.intent,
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

