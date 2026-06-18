from typing import TypedDict, Annotated, Literal
from langgraph.graph import add_messages

class TelecomState(TypedDict):
    """Shared state for the generic multi-agent support platform."""
    messages: Annotated[list, add_messages]
    customer_name: str
    phone_number: str
    account_number: str
    customer_identifier: str
    issue_type: str
    is_verified: bool
    verification_status: str
    verification_action: str
    # Set by supervisor
    intent: str
    sentiment: str
    next_agent: str
    # Required by langgraph's create_react_agent
    remaining_steps: int
