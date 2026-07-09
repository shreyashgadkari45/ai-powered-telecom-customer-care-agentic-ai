from typing import Literal
from pydantic import BaseModel, Field
from langchain_core.messages import SystemMessage
from loguru import logger
from graph.agents.specialists import get_llm
from graph.agent_registry import build_supervisor_agent_list, get_agent_names
from graph.intent_router import classify_issue
from graph.prompts.supervisor import supervisor_prompt
from graph.state import TelecomState

class SupervisorDecision(BaseModel):
    intent: str = Field(description="The primary intent of the customer's request.")
    
    sentiment: Literal[
        "CALM", "CONFUSED", "FRUSTRATED", "ANGRY", "ESCALATING"
    ] = Field(description="The current sentiment of the customer.")
    
    next_agent: str = Field(description="The registered specialist agent to route the request to.")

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
    if existing_agent in set(get_agent_names(include_general=False)) and len(text.split()) <= 5:
        return {
            "intent": state.get("intent", "GENERAL_INQUIRY"),
            "sentiment": state.get("sentiment", "CALM"),
            "next_agent": existing_agent,
        }
    return classify_issue(text)


def _fallback_decision(state: TelecomState):
    return {
        "intent": state.get("intent") or "GENERAL_INQUIRY",
        "sentiment": state.get("sentiment") or "CALM",
        "next_agent": "general",
    }

def supervisor_node(state: TelecomState):
    keyword_route = _keyword_decision(state)
    if keyword_route:
        return keyword_route

    llm = get_llm()
    structured_llm = llm.with_structured_output(SupervisorDecision)
    
    # We only need the latest few messages to determine routing, but we'll pass the full context
    dynamic_prompt = (
        f"{supervisor_prompt}\n\n"
        "Registered specialist agents:\n"
        f"{build_supervisor_agent_list()}\n\n"
        "Set next_agent to exactly one registered agent name."
    )
    messages = [SystemMessage(content=dynamic_prompt)] + state["messages"]
    
    try:
        decision = structured_llm.invoke(messages)
    except Exception as exc:
        logger.warning(f"Supervisor structured routing failed; falling back to general. Error: {exc}")
        return _fallback_decision(state)

    next_agent = decision.next_agent if decision.next_agent in get_agent_names() else "general"
    
    # Return the state updates
    return {
        "intent": decision.intent,
        "sentiment": decision.sentiment,
        "next_agent": next_agent
    }
