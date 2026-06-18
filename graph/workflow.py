import sqlite3
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite import SqliteSaver
from graph.agents.verification import verification_node
from graph.state import TelecomState
from graph.agents.supervisor import supervisor_node
from graph.agents.specialists import create_specialists

# Create SQLite connection for checkpointer
# LangGraph's SqliteSaver needs an open sqlite3 connection. 
# We'll initialize it when compiling the graph.
conn = sqlite3.connect("langgraph_checkpoints.db", check_same_thread=False)
memory = SqliteSaver(conn)

def route_from_supervisor(state: TelecomState) -> str:
    # Read the next_agent from state, default to general if missing
    return state.get("next_agent", "general")


def route_from_verification(state: TelecomState) -> str:
    return state.get("verification_action", "wait")

def build_workflow():
    builder = StateGraph(TelecomState)
    
    # Add Verification
    builder.add_node("verification", verification_node)

    # Add Supervisor
    builder.add_node("supervisor", supervisor_node)
    
    # Add Specialists
    specialists = create_specialists()
    for name, agent in specialists.items():
        builder.add_node(name, agent)
        
    # Define Routing
    builder.add_edge(START, "verification")

    builder.add_conditional_edges(
        "verification",
        route_from_verification,
        {
            "continue": "supervisor",
            "wait": END,
        }
    )
    
    # Conditional edges from supervisor to specialists or END
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "technical": "technical",
            "billing": "billing",
            "account": "account",
            "product": "product",
            "order": "order",
            "general": "general"
        }
    )
    
    # All specialists return back to supervisor to decide next steps or FINISH
    # Wait, if a specialist returns, it usually answers the user.
    # In LangGraph multi-agent, we usually go Specialist -> END for a single turn,
    # because we return the answer to the user. The next user message will start at START -> Supervisor.
    for name in specialists.keys():
        builder.add_edge(name, END)
        
    return builder.compile(checkpointer=memory)

# Export the compiled graph
graph = build_workflow()
# print(graph.get_graph().draw_ascii())
