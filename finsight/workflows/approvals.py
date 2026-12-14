"""Persistent HITL: an interrupted node has no side effects before approval."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from finsight.memory.manager import MemoryManager


class ActionState(TypedDict, total=False):
    action_id: str
    action: dict
    approved: bool
    result: str


def build_approval_graph(memory: MemoryManager, checkpointer):
    def review(state):
        action = state["action"]
        # Show concrete target/content. Never persist an LLM-supplied approval flag.
        decision = interrupt(
            {
                "action_id": state["action_id"],
                "action": action,
                "message": "Review this persistent change before approving.",
            }
        )
        approved = isinstance(decision, dict) and decision.get("approved") is True
        return {"approved": approved}

    def apply(state):
        if not state["approved"]:
            return {"result": "Rejected. No persistent change was made."}
        return {"result": memory.apply_approved(state["action_id"], state["action"])}

    builder = StateGraph(ActionState)
    builder.add_node("review", review)
    builder.add_node("apply", apply)
    builder.add_edge(START, "review")
    builder.add_edge("review", "apply")
    builder.add_edge("apply", END)
    return builder.compile(checkpointer=checkpointer)
