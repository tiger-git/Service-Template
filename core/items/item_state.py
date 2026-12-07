from dataclasses import dataclass

from langgraph.graph import add_messages
from typing import TypedDict, Annotated

class DemoAgentState(TypedDict):
    messages: Annotated[list, add_messages]


@dataclass
class DemoContext:
    user_id: str