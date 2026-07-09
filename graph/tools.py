from langchain_core.tools import tool
from pydantic import BaseModel, Field
import db


class SearchProductsInput(BaseModel):
    query: str = Field(
        default="",
        description="Optional product name, feature, or keyword to search for. Use an empty string when not needed.",
    )
    max_price: int | str = Field(
        default=0,
        description="Maximum product price. Use integer 0 when there is no price limit; numeric strings are accepted as a fallback.",
    )
    category: str = Field(
        default="",
        description="Optional product category such as phone, watch, earbuds, SIM, or plan. Use an empty string when not needed.",
    )

# --- Account & Profile ---

@tool
def get_customer_profile(phone_number: str) -> str:
    """Fetch the complete customer profile including name, account number, status, and plan."""
    return db.get_customer_profile(phone_number)

@tool
def user_account_details(mobile_no: str) -> str:
    """Fetch the user account details from the database using their mobile number."""
    return db.get_customer_profile(mobile_no)

@tool
def check_account_status(phone_number: str) -> str:
    """Check the current account status and KYC verification."""
    return db.check_account_status(phone_number)

@tool
def check_active_plan(phone_number: str) -> str:
    """Check the details of the active plan, including remaining data and voice minutes."""
    return db.check_active_plan(phone_number)

# --- Memory ---

@tool
def remember_user_preference(phone_number: str, fact_description: str) -> str:
    """Save a key fact, preference, or detail about the user into their long-term memory profile. 
    Use this to remember things they explicitly ask you to remember, or important context for future interactions."""
    success = db.save_user_fact(phone_number, fact_description)
    if success:
        return f"Successfully saved fact for {phone_number}: {fact_description}"
    return "Failed to save fact to memory."

@tool
def log_customer_issue(phone_number: str, issue_summary: str) -> str:
    """Save a summary of the customer's issue before closing the chat.
    Use this to log the problem they faced and the resolution status so future agents know what happened."""
    success = db.log_customer_issue(phone_number, issue_summary)
    if success:
        return f"Successfully logged issue for {phone_number}: {issue_summary}"
    return "Failed to log issue."

# --- Network ---

@tool
def check_network_status(phone_number: str) -> str:
    """Check the general network status and coverage (4G/5G) for the customer's area."""
    return db.check_network_status(phone_number)

@tool
def check_tower_status(location: str) -> str:
    """Check the operational status and load of the cell tower at a specific location."""
    return db.check_tower_status(location)

@tool
def check_outage(location: str) -> str:
    """Check if there is a declared network outage in a specific location/area."""
    return db.check_outage(location)

@tool
def check_signal_quality(phone_number: str) -> str:
    """Check the specific signal strength (dBm) and quality for the customer's device."""
    return db.check_signal_quality(phone_number)

# --- Voice & SMS ---

@tool
def check_voice_service(phone_number: str) -> str:
    """Check if voice services (including VoLTE and call forwarding) are active."""
    return db.check_voice_service(phone_number)

@tool
def check_sms_service(phone_number: str) -> str:
    """Check if SMS services (local and international) are active."""
    return db.check_sms_service(phone_number)

@tool
def check_message_center(phone_number: str) -> str:
    """Check the SMS Message Center (SMSC) configuration for the customer's SIM."""
    return db.check_message_center(phone_number)

# --- Recharge & Payment ---

@tool
def check_recharge_history(phone_number: str) -> str:
    """Retrieve the recent recharge history and transaction status."""
    return db.check_recharge_history(phone_number)

@tool
def verify_transaction(transaction_id: str) -> str:
    """Verify the status of a specific payment transaction using its ID."""
    return db.verify_transaction(transaction_id)

@tool
def check_payment_gateway(phone_number: str) -> str:
    """Check if the payment gateway is operational or experiencing issues."""
    return db.check_payment_gateway(phone_number)

@tool
def verify_order_payment(transaction_id: str) -> str:
    """Check ecommerce payment status when money was deducted but an order was not placed."""
    return db.verify_order_payment(transaction_id)

# --- Billing ---

@tool
def check_billing(phone_number: str) -> str:
    """Get a quick summary of the current bill amount and due date."""
    return db.check_billing(phone_number)

@tool
def get_bill(phone_number: str) -> str:
    """Get the full, detailed bill including a breakdown of charges and taxes."""
    return db.get_bill(phone_number)

@tool
def get_usage(phone_number: str) -> str:
    """Get the usage breakdown (data, voice, SMS) for the current billing cycle."""
    return db.get_usage(phone_number)

@tool
def get_charges(phone_number: str) -> str:
    """Get an itemized list of all charges on the current bill."""
    return db.get_charges(phone_number)

# --- SIM ---

@tool
def check_sim_status(phone_number: str) -> str:
    """Check if the SIM card is active, blocked, or damaged."""
    return db.check_sim_status(phone_number)

@tool
def activate_sim(phone_number: str) -> str:
    """Submit a request to activate a new or existing SIM card."""
    return db.activate_sim(phone_number)

@tool
def replace_sim(phone_number: str) -> str:
    """Submit a request to replace a lost or damaged SIM card."""
    return db.replace_sim(phone_number)

@tool
def generate_esim(phone_number: str) -> str:
    """Generate and send an eSIM QR code for the phone number."""
    return db.generate_esim(phone_number)

# --- Broadband / Fiber ---

@tool
def check_router_status(customer_id: str) -> str:
    """Check the online status, uptime, and firmware of the broadband router."""
    return db.check_router_status(customer_id)

@tool
def check_fiber_status(customer_id: str) -> str:
    """Check the physical fiber link status, optical power, and speed."""
    return db.check_fiber_status(customer_id)

@tool
def check_installation_status(customer_id: str) -> str:
    """Check the status of a new broadband or fiber installation."""
    return db.check_installation_status(customer_id)

# --- Roaming ---

@tool
def check_roaming_status(phone_number: str) -> str:
    """Check if international or national roaming is activated."""
    return db.check_roaming_status(phone_number)

@tool
def check_partner_network(location: str) -> str:
    """Check available partner networks in a specific roaming location (country/city)."""
    return db.check_partner_network(location)

@tool
def check_roaming_pack(phone_number: str) -> str:
    """Check active roaming packs and view available roaming pack options."""
    return db.check_roaming_pack(phone_number)

# --- Ticketing & Escalation ---

@tool
def create_ticket(issue_details: str) -> str:
    """Create a new support ticket for an unresolved issue. Pass a JSON string with details."""
    return db.create_ticket(issue_details)

@tool
def update_ticket(ticket_id: str, update_details: str) -> str:
    """Update an existing support ticket with new information."""
    return db.update_ticket(ticket_id, update_details)

@tool
def schedule_engineer_visit(customer_id: str) -> str:
    """Schedule a field engineer visit for physical troubleshooting."""
    return db.schedule_engineer_visit(customer_id)

@tool
def escalate_to_human(ticket_id: str) -> str:
    """Escalate a critical or unresolved ticket directly to a human support agent."""
    return db.escalate_to_human(ticket_id)

# --- Ecommerce Orders & Products ---

@tool
def get_order_details(order_id: str) -> str:
    """Fetch ecommerce order status, product, courier, tracking number, delivery date, and payment details by order ID."""
    return db.get_order_details(order_id)

@tool
def get_customer_orders(phone_number: str) -> str:
    """List known ecommerce orders for a customer phone number when they do not know the order ID."""
    return db.get_customer_orders(phone_number)

@tool(args_schema=SearchProductsInput)
def search_products(query: str = "", max_price: int | str = 0, category: str = "") -> str:
    """Search sample ecommerce products by query/category and optional maximum price. Use integer max_price=0 when there is no price limit."""
    try:
        normalized_max_price = int(str(max_price).strip() or "0")
    except (TypeError, ValueError):
        normalized_max_price = 0
    product_context = f"{query} {category}".lower()
    high_value_terms = ("phone", "mobile", "smartphone", "watch", "headphone", "earbud", "speaker")
    if 0 < normalized_max_price < 100 and any(term in product_context for term in high_value_terms):
        normalized_max_price *= 1000
    category_aliases = {
        "phone": "Mobile",
        "smartphone": "Mobile",
        "mobile phone": "Mobile",
        "watch": "Smartwatch",
        "earbuds": "Audio",
        "earphone": "Audio",
        "earphones": "Audio",
        "headphone": "Audio",
        "headphones": "Audio",
        "speaker": "Audio",
        "shoe": "Footwear",
        "shoes": "Footwear",
    }
    normalized_category = category_aliases.get(category.strip().lower(), category)
    price_limit = normalized_max_price if normalized_max_price > 0 else None
    return db.search_products(query=query, max_price=price_limit, category=normalized_category)

@tool
def get_product_details(product_id_or_name: str) -> str:
    """Fetch product details such as price, stock, battery life, and Bluetooth calling support."""
    return db.get_product_details(product_id_or_name)

@tool
def cancel_order(order_id: str) -> str:
    """Cancel an ecommerce order if it is eligible and return refund information."""
    return db.cancel_order(order_id)

@tool
def initiate_return(order_id: str, reason: str = "Customer return request") -> str:
    """Start a return/replacement workflow for an order and return pickup/refund details."""
    return db.initiate_return(order_id, reason)

# --- Tool Groupings ---

NETWORK_TOOLS = [
    check_network_status, check_tower_status, check_outage, check_signal_quality
]

VOICE_SMS_TOOLS = [
    check_voice_service, check_sms_service, check_message_center
]

RECHARGE_TOOLS = [
    verify_transaction, verify_order_payment, check_recharge_history, check_payment_gateway
]

BILLING_TOOLS = [
    check_billing, get_bill, get_usage, get_charges
]

SIM_TOOLS = [
    check_sim_status, activate_sim, replace_sim, generate_esim
]

BROADBAND_TOOLS = [
    check_router_status, check_fiber_status, check_installation_status
]

ROAMING_TOOLS = [
    check_roaming_status, check_partner_network, check_roaming_pack
]

ACCOUNT_TOOLS = [
    get_customer_profile, check_account_status, check_active_plan
]

TICKETING_TOOLS = [
    create_ticket, update_ticket, schedule_engineer_visit, escalate_to_human
]

ECOMMERCE_TOOLS = [
    get_order_details, get_customer_orders, search_products, get_product_details,
    cancel_order, initiate_return, verify_order_payment
]

ALL_TOOLS = (
    NETWORK_TOOLS + VOICE_SMS_TOOLS + RECHARGE_TOOLS + BILLING_TOOLS +
    SIM_TOOLS + BROADBAND_TOOLS + ROAMING_TOOLS + ACCOUNT_TOOLS + TICKETING_TOOLS +
    ECOMMERCE_TOOLS
)
