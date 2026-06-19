from langchain_groq import ChatGroq
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import SystemMessage
import os
import graph.tools as t
from graph.prompts import (
    account_prompt,
    billing_prompt,
    general_prompt,
    order_prompt,
    product_prompt,
    technical_prompt,
)


REQUEST_STYLE_KEYWORDS = (
    "buy",
    "purchase",
    "want to buy",
    "need to buy",
    "want a new",
    "need a new",
    "looking for",
    "new sim",
    "new connection",
    "apply for",
    "book",
    "plan details",
    "offer details",
)


def latest_user_message(state) -> str:
    for message in reversed(state.get("messages", [])):
        if getattr(message, "type", "") == "human":
            return str(message.content).strip().lower()
    return ""


def specialist_response_mode(system_prompt: str, user_text: str) -> str:
    if "General Support Agent" in system_prompt:
        return "general"

    if (
        user_text
        and any(keyword in user_text for keyword in REQUEST_STYLE_KEYWORDS)
        and (
            "Product Support Agent" in system_prompt
            or "Order Support Agent" in system_prompt
        )
    ):
        return "request"

    return "issue"

def get_llm():
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is required.")
    return ChatGroq(model="llama-3.3-70b-versatile", temperature=0, max_tokens=180)

def state_modifier(system_prompt: str):
    def modifier(state):
        phone_no = state.get('phone_number', 'Unknown')
        user_text = latest_user_message(state)
        
        # Fetch full customer profile to inject directly into context
        import db
        profile_info = ""
        memory_facts = []
        past_issues = []
        if phone_no and phone_no != 'Unknown':
            profile_info = db.get_customer_profile(phone_no)
            memory_facts = db.get_user_facts(phone_no)
            past_issues = db.get_customer_issues(phone_no)
        
        memory_text = "\n".join([f"- {fact}" for fact in memory_facts]) if memory_facts else "No saved preferences."
        issues_text = "\n".join([f"- {issue}" for issue in past_issues]) if past_issues else "No past issues logged."
        
        is_general_agent = "General Support Agent" in system_prompt
        base_context = (
            f"--- CUSTOMER CONTEXT ---\n"
            f"Customer Name: {state.get('customer_name', 'Unknown')}\n"
            f"Phone Number: {phone_no}\n"
            f"Account Number: {state.get('account_number', 'Unknown')}\n"
            f"Issue Type: {state.get('issue_type', 'Unknown')}\n"
            f"Intent: {state.get('intent', 'Unknown')}\n"
            f"Sentiment: {state.get('sentiment', 'Unknown')}\n"
            f"--- FULL PROFILE ---\n"
            f"{profile_info}\n"
            f"--- LONG TERM MEMORY (Preferences & Facts) ---\n"
            f"{memory_text}\n"
            f"--- PAST ISSUES ---\n"
            f"{issues_text}\n"
            f"Use the customer context directly. Do not ask for phone number or account number again.\n"
        )

        response_mode = specialist_response_mode(system_prompt, user_text)

        if is_general_agent:
            behavior_rules = (
                "Voice/chat rule: be brief, natural, and conversational.\n"
                "If the latest user message is only a greeting, greet them and ask for the issue.\n"
                "If the latest user message is only an acknowledgement such as ok, okay, thanks, thank you, or bye, reply naturally and briefly.\n"
                "For acknowledgement-only replies, do not repeat the issue-routed template and do not reopen the support flow.\n"
                "If the latest user message is unrelated to service support, do not answer the off-topic question.\n"
                "For off-topic questions, reply briefly that you can help only with service-related support such as technical, billing, account, product, or order queries.\n"
                "If the issue is unclear, ask one short clarifying question.\n\n"
            )
        elif response_mode == "request":
            behavior_rules = (
                "Voice/chat rule: help the customer complete the request in the same session where possible.\n"
                "The latest user message is a request or purchase intent, not a complaint.\n"
                "Do not call it an issue unless the user describes a problem.\n"
                "Use available tools when they can check the customer account, status, ticket, order, plan, bill, or service.\n"
                "Ask at most one clear follow-up question when required information is missing.\n"
                "If the request cannot be completed directly, create or explain the next support action and summarize what has been captured.\n\n"
            )
        else:
            behavior_rules = (
                "Voice/chat rule: actively troubleshoot and try to solve the issue in this same session.\n"
                "Do not stop at a routing confirmation when you can help diagnose, check status, explain the likely cause, or give next steps.\n"
                "Use available tools when they can check account, service, billing, network, SIM, broadband, order, or ticket status.\n"
                "Ask at most one focused follow-up question at a time if more detail is needed.\n"
                "For voice, keep the answer natural and organized: acknowledge the issue, share the check or reasoning, then give the next action.\n"
                "If the issue cannot be resolved through self-service or tools, create a ticket or explain escalation and summarize the captured issue.\n\n"
            )

        context = base_context + behavior_rules
        final_prompt = context + system_prompt
        print(f"\n[AGENT ACTIVE] The {system_prompt.splitlines()[0].replace('You are the ', '')} is now handling the request.")
        return [SystemMessage(content=final_prompt)] + state["messages"]
    return modifier

def create_specialists():
    llm = get_llm()
    
    from graph.state import TelecomState
    
    import graph.tools as t
    
    memory_tools = [t.remember_user_preference, t.log_customer_issue, t.user_account_details]
    
    agents = {
        "technical": create_react_agent(llm, tools=memory_tools + t.NETWORK_TOOLS + t.BROADBAND_TOOLS + t.SIM_TOOLS, prompt=state_modifier(technical_prompt), state_schema=TelecomState),
        "billing": create_react_agent(llm, tools=memory_tools + t.BILLING_TOOLS + t.RECHARGE_TOOLS + t.ECOMMERCE_TOOLS, prompt=state_modifier(billing_prompt), state_schema=TelecomState),
        "account": create_react_agent(llm, tools=memory_tools + t.ACCOUNT_TOOLS, prompt=state_modifier(account_prompt), state_schema=TelecomState),
        "product": create_react_agent(llm, tools=memory_tools + t.ACCOUNT_TOOLS + t.TICKETING_TOOLS + t.ECOMMERCE_TOOLS, prompt=state_modifier(product_prompt), state_schema=TelecomState),
        "order": create_react_agent(llm, tools=memory_tools + t.TICKETING_TOOLS + t.ECOMMERCE_TOOLS, prompt=state_modifier(order_prompt), state_schema=TelecomState),
        "general": create_react_agent(llm, tools=memory_tools + t.ACCOUNT_TOOLS + t.TICKETING_TOOLS + t.ECOMMERCE_TOOLS, prompt=state_modifier(general_prompt), state_schema=TelecomState),
    }
    return agents
