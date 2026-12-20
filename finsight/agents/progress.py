"""Time the AI steps and report them while they happen."""

import json
import time

from langchain.agents.middleware import AgentMiddleware


def _result(message) -> tuple[str, str]:
    if getattr(message, "status", "success") == "error":
        return "failed", "Did not finish; the report continues without it"
    try:
        count = len(json.loads(message.content)["findings"])
    except (KeyError, TypeError, ValueError):
        return "complete", "Finished"
    return "complete", f"{count} finding{'' if count == 1 else 's'}"


class AgentProgress(AgentMiddleware):
    """Follow the manager from handing out tasks, through each specialist, to the final report."""

    def __init__(self, on_event=None):
        super().__init__()
        self.on_event = on_event
        self.items: dict[str, dict] = {}
        self._started: dict[str, float] = {}

    def start(self, agent: str):
        self._started[agent] = time.monotonic()
        if self.on_event:
            self.on_event({"agent": agent, "status": "running", "detail": ""})

    def finish(self, agent: str, status: str, detail: str):
        seconds = round(time.monotonic() - self._started[agent], 2)
        item = {"agent": agent, "status": status, "detail": detail, "seconds": seconds}
        self.items[agent] = item
        if self.on_event:
            self.on_event(item)

    def finish_open(self, status: str, detail: str):
        """Close steps still running, such as the final writing or after an error."""
        for agent in [name for name in self._started if name not in self.items]:
            self.finish(agent, status, detail)

    async def awrap_tool_call(self, request, handler):
        if request.tool_call["name"] != "task":
            return await handler(request)
        agent = str(request.tool_call["args"].get("subagent_type"))
        if "delegation" in self._started and "delegation" not in self.items:
            self.finish("delegation", "complete", "Tasks handed out")
        self.start(agent)
        result = await handler(request)
        update = getattr(result, "update", None)
        message = update["messages"][-1] if isinstance(update, dict) else result
        self.finish(agent, *_result(message))
        if agent == "synthesis-analyst":
            self.start("Synthesis")
        return result
