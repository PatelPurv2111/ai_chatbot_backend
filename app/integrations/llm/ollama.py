"""Ollama adapter using the native ``/api/chat`` endpoint.

The native API is used instead of Ollama's OpenAI-compatible one because only it
accepts ``num_ctx``; the compatible endpoint silently truncates long tool results
to the server's default context window.
"""

import json
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from app.domain.chat.model import (
    ChatModelError,
    ModelMessage,
    ModelReply,
    ToolCall,
    ToolSpec,
)

# One retry covers a model that is still loading or a dropped connection.
ATTEMPTS = 2


def _message(message: ModelMessage) -> dict[str, Any]:
    body: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        body["tool_calls"] = [
            {"function": {"name": call.name, "arguments": call.arguments}}
            for call in message.tool_calls
        ]
    if message.tool_name:
        body["tool_name"] = message.tool_name
    return body


def tool_schema(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _calls(message: dict[str, Any]) -> tuple[ToolCall, ...]:
    return tuple(
        ToolCall(
            id=f"call_{uuid.uuid4().hex[:12]}",
            name=str(call["function"]["name"]),
            arguments=call["function"].get("arguments") or {},
        )
        for call in message.get("tool_calls") or ()
    )


def _chunk(line: str) -> dict[str, Any]:
    try:
        chunk = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ChatModelError("Ollama returned invalid JSON") from exc
    if not isinstance(chunk, dict):
        raise ChatModelError("Ollama returned an unexpected stream chunk")
    if "error" in chunk:
        raise ChatModelError(f"Ollama error: {str(chunk['error'])[:300]}")
    return chunk


class OllamaChatModel:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_seconds: float,
        context_tokens: int,
        temperature: float,
        max_output_tokens: int = 1024,
        repeat_penalty: float = 1.1,
        keep_alive: str = "-1",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = model
        self._url = base_url.rstrip("/") + "/api/chat"
        self._timeout = timeout_seconds
        self._keep_alive = keep_alive
        self._options = {
            "num_ctx": context_tokens,
            "temperature": temperature,
            # Ollama's default of -1 means no limit.
            "num_predict": max_output_tokens,
            "repeat_penalty": repeat_penalty,
        }
        self._transport = transport

    def _payload(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec], stream: bool
    ) -> dict[str, Any]:
        # Accept integer -1 for indefinite keep alive or a duration string.
        # String "-1" without units is rejected by Go duration parser in Ollama.
        keep_alive: int | str
        if isinstance(self._keep_alive, str) and self._keep_alive.strip() == "-1":
            keep_alive = -1
        else:
            keep_alive = self._keep_alive

        payload: dict[str, Any] = {
            "model": self.name,
            "messages": [_message(message) for message in messages],
            "stream": stream,
            "options": self._options,
            "keep_alive": keep_alive,
        }
        if tools:
            payload["tools"] = [tool_schema(tool) for tool in tools]
        return payload

    async def complete_structured(
        self, messages: Sequence[ModelMessage], schema: dict[str, Any]
    ) -> ModelReply:
        payload = self._payload(messages, [], stream=False)
        payload["format"] = schema
        payload["messages"].append({"role": "system", "content": json.dumps(schema)})
        body = await self._post(payload)
        try:
            return ModelReply(str(body["message"]["content"]))
        except (KeyError, TypeError) as exc:
            raise ChatModelError("Malformed structured response") from exc

    async def complete(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> ModelReply:
        body = await self._post(self._payload(messages, tools, stream=False))
        try:
            message = body["message"]
            return ModelReply(
                content=str(message.get("content") or ""),
                tool_calls=_calls(message),
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ChatModelError(f"Unexpected Ollama response: {exc}") from exc

    async def stream(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> AsyncIterator[str | ModelReply]:
        payload = self._payload(messages, tools, stream=True)
        last_error: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport
        ) as client:
            for _ in range(ATTEMPTS):
                started = False
                try:
                    async with client.stream(
                        "POST", self._url, json=payload
                    ) as response:
                        if response.status_code >= 500:
                            last_error = ChatModelError(
                                f"Ollama returned {response.status_code}"
                            )
                            continue
                        if response.status_code != 200:
                            detail = (await response.aread())[:300]
                            raise ChatModelError(
                                f"Ollama returned {response.status_code}: {detail!r}"
                            )
                        content: list[str] = []
                        calls: list[ToolCall] = []
                        async for line in response.aiter_lines():
                            if not line.strip():
                                continue
                            chunk = _chunk(line)
                            message = chunk.get("message") or {}
                            if text := message.get("content"):
                                started = True
                                content.append(str(text))
                                yield str(text)
                            calls.extend(_calls(message))
                            if chunk.get("done"):
                                break
                        yield ModelReply("".join(content), tuple(calls))
                        return
                except httpx.TimeoutException as exc:
                    raise ChatModelError("Ollama request timed out") from exc
                except httpx.TransportError as exc:
                    # Retrying after text was sent would repeat it on screen.
                    if started:
                        raise ChatModelError(f"Ollama stream broke: {exc}") from exc
                    last_error = exc
        raise ChatModelError(f"Ollama unavailable: {last_error}")

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport
        ) as client:
            for _ in range(ATTEMPTS):
                try:
                    response = await client.post(self._url, json=payload)
                except httpx.TimeoutException as exc:
                    # A timed-out generation would only time out again.
                    raise ChatModelError("Ollama request timed out") from exc
                except httpx.TransportError as exc:
                    last_error = exc
                    continue
                if response.status_code >= 500:
                    last_error = ChatModelError(
                        f"Ollama returned {response.status_code}"
                    )
                    continue
                if response.status_code != 200:
                    raise ChatModelError(
                        f"Ollama returned {response.status_code}: {response.text[:300]}"
                    )
                try:
                    return dict(response.json())
                except json.JSONDecodeError as exc:
                    raise ChatModelError("Ollama returned invalid JSON") from exc
        raise ChatModelError(f"Ollama unavailable: {last_error}")
