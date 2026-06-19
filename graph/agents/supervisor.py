from typing import Literal
from pydantic import BaseModel, Field
from langchain_core.messages import SystemMessage
from graph.agents.specialists import get_llm
from graph.intent_router import classify_issue
from graph.prompts.supervisor import supervisor_prompt
from graph.state import TelecomState

class SupervisorDecision(BaseModel):
    intent: Literal[
        "TECHNICAL_ISSUE", "BILLING_ISSUE", "ACCOUNT_ISSUE",
        "PRODUCT_SERVICE_ISSUE", "ORDER_DELIVERY_ISSUE",
        "COMPLAINT", "ESCALATION_REQUEST", "GENERAL_INQUIRY"
    ] = Field(description="The primary intent of the customer's request.")
    
    sentiment: Literal[
        "CALM", "CONFUSED", "FRUSTRATED", "ANGRY", "ESCALATING"
    ] = Field(description="The current sentiment of the customer.")
    
    next_agent: Literal[
        "technical", "billing", "account", "product", "order", "general"
    ] = Field(
        description="The specialist agent to route the request to."
    )

def _latest_user_text(state: TelecomState) -> str:
    for message in reversed(state.get("messages", [])):
        if getattr(message, "type", "") == "human":
            return message.content.lower()
    return ""

def _keyword_decision(state: TelecomState):
    text = _latest_user_text(state)
    if not text:
        return None
    existing_agent = state.get("next_agent")
    if existing_agent in {"technical", "billing", "account", "product", "order"} and len(text.split()) <= 5:
        return {
            "intent": state.get("intent", "GENERAL_INQUIRY"),
            "sentiment": state.get("sentiment", "CALM"),
            "next_agent": existing_agent,
        }
    return classify_issue(text)

def supervisor_node(state: TelecomState):
    keyword_route = _keyword_decision(state)
    if keyword_route:
        return keyword_route

    llm = get_llm()
    structured_llm = llm.with_structured_output(SupervisorDecision)
    
    # We only need the latest few messages to determine routing, but we'll pass the full context
    messages = [SystemMessage(content=supervisor_prompt)] + state["messages"]
    
    decision = structured_llm.invoke(messages)
    
    # Return the state updates
    return {
        "intent": decision.intent,
        "sentiment": decision.sentiment,
        "next_agent": decision.next_agent
    }
