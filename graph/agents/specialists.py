from langchain_groq import ChatGroq
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import SystemMessage
import os
import graph.tools as t
from graph.agent_registry import AgentSpec, get_agent_specs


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


def specialist_response_mode_for_spec(spec: AgentSpec, user_text: str) -> str:
    if spec.name == "general":
        return "general"

    if user_text and spec.request_keywords and any(keyword in user_text for keyword in spec.request_keywords):
        return "request"

    return "issue"

def get_llm():
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is required.")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    try:
        max_tokens = int(os.getenv("GROQ_MAX_TOKENS", "120"))
    except ValueError:
        max_tokens = 120
    return ChatGroq(model=model, temperature=0, max_tokens=max_tokens)

def state_modifier(system_prompt: str, spec: AgentSpec | None = None):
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
        
        is_general_agent = spec.name == "general" if spec else "General Support Agent" in system_prompt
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

        response_mode = (
            specialist_response_mode_for_spec(spec, user_text)
            if spec
            else specialist_response_mode(system_prompt, user_text)
        )

        if is_general_agent:
            behavior_rules = (
                "Voice/chat rule: reply fast with 1-2 short spoken sentences unless a tool result needs detail.\n"
                "If the latest user message is only a greeting, greet them and ask for the issue.\n"
                "If the latest user message is only an acknowledgement such as ok, okay, thanks, thank you, or bye, reply naturally and briefly.\n"
                "For acknowledgement-only replies, do not repeat the issue-routed template and do not reopen the support flow.\n"
                "If the latest user message is unrelated to service support, do not answer the off-topic question.\n"
                "For off-topic questions, reply briefly that you can help only with service-related support such as technical, billing, account, product, or order queries.\n"
                "If the issue is unclear, ask one short clarifying question.\n\n"
            )
        elif response_mode == "request":
            behavior_rules = (
                "Voice/chat rule: reply fast with 1-2 short spoken sentences, then ask one next question only if needed.\n"
                "The latest user message is a request or purchase intent, not a complaint.\n"
                "Do not call it an issue unless the user describes a problem.\n"
                "Use available tools when they can check the customer account, status, ticket, order, plan, bill, or service.\n"
                "Ask at most one clear follow-up question when required information is missing.\n"
                "If the request cannot be completed directly, create or explain the next support action and summarize what has been captured.\n\n"
            )
        else:
            behavior_rules = (
                "Voice/chat rule: reply fast with 1-2 short spoken sentences, then give one clear next action.\n"
                "Do not stop at a routing confirmation when you can help diagnose, check status, explain the likely cause, or give next steps.\n"
                "Use available tools only when they can check ecommerce account, payment, order, product catalog, return, replacement, or ticket status.\n"
                "Ask at most one focused follow-up question at a time if more detail is needed.\n"
                "For voice, keep the answer natural and organized: acknowledge the issue, share the check or reasoning, then give the next action.\n"
                "If the issue cannot be resolved through self-service or tools, create a ticket or explain escalation and summarize the captured issue.\n\n"
            )

        if spec and spec.response_guidelines:
            behavior_rules += (
                "Agent-specific response guidelines:\n"
                + "\n".join(f"- {rule}" for rule in spec.response_guidelines)
                + "\n\n"
            )

        behavior_rules += (
            "Voice/chat channel rule: keep spoken replies short and natural. "
            "When the answer contains a long list, detailed steps, IDs, URLs, product options, order details, billing fields, documents, or troubleshooting instructions, "
            "say briefly that the details are listed in chat and continue the detailed content there. "
            "Do not read long lists aloud on a voice call.\n\n"
            "Never expose internal tool call syntax, XML-like function tags, JSON tool calls, or implementation details to the customer. "
            "Only provide the final customer-facing answer.\n\n"
        )

        context = base_context + behavior_rules
        final_prompt = context + system_prompt
        agent_label = spec.name if spec else system_prompt.splitlines()[0].replace("You are the ", "")
        print(f"\n[AGENT ACTIVE] The {agent_label} agent is now handling the request.")
        return [SystemMessage(content=final_prompt)] + state["messages"]
    return modifier


def resolve_tool_groups(group_names: tuple[str, ...]) -> list:
    tool_groups = {
        "memory": [t.remember_user_preference, t.log_customer_issue, t.user_account_details],
        "network": t.NETWORK_TOOLS,
        "voice_sms": t.VOICE_SMS_TOOLS,
        "recharge": t.RECHARGE_TOOLS,
        "billing": t.BILLING_TOOLS,
        "sim": t.SIM_TOOLS,
        "broadband": t.BROADBAND_TOOLS,
        "roaming": t.ROAMING_TOOLS,
        "account": t.ACCOUNT_TOOLS,
        "ticketing": t.TICKETING_TOOLS,
        "ecommerce": t.ECOMMERCE_TOOLS,
    }

    tools = []
    seen = set()
    for group_name in group_names:
        for tool in tool_groups.get(group_name, []):
            tool_name = getattr(tool, "name", repr(tool))
            if tool_name not in seen:
                tools.append(tool)
                seen.add(tool_name)
    return tools

def create_specialists():
    llm = get_llm()
    
    from graph.state import TelecomState

    agents = {}
    for spec in get_agent_specs().values():
        agents[spec.name] = create_react_agent(
            llm,
            tools=resolve_tool_groups(spec.tool_groups),
            prompt=state_modifier(spec.prompt, spec),
            state_schema=TelecomState,
        )
    return agents
