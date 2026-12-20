"""Chat model interface.

Adapters (Ollama now, a hosted OpenAI-compatible model later) implement
``ChatModel``. The model only *proposes* tool calls; ``ChatOrchestrator`` decides
whether they run.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


class ChatModelError(Exception):
    """The model server failed or timed out. The message is never shown to users."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    # Raw arguments exactly as the model produced them; validated before use.
    arguments: dict[str, Any] | str


@dataclass(frozen=True, slots=True)
class ModelMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    # For role="tool": which call this answers.
    tool_call_id: str | None = None
    tool_name: str | None = None
    source_metadata: tuple[dict[str, Any], ...] = ()
    operation_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ModelReply:
    content: str
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)


class ChatModel(Protocol):
    name: str

    async def complete(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> ModelReply: ...

    async def complete_structured(
        self, messages: Sequence[ModelMessage], schema: dict[str, Any]
    ) -> ModelReply: ...

    def stream(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> AsyncIterator[str | ModelReply]:
        """Yield text as it is generated, then exactly one complete ``ModelReply``."""
        ...
