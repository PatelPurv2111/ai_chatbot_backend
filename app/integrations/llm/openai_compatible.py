"""Adapter for hosted models behind an OpenAI-compatible ``/chat/completions``."""

import json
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
from app.integrations.llm.ollama import ATTEMPTS, tool_schema


def _message(message: ModelMessage) -> dict[str, Any]:
    body: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        body["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": call.arguments
                    if isinstance(call.arguments, str)
                    else json.dumps(call.arguments),
                },
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id:
        body["tool_call_id"] = message.tool_call_id
    return body


def _strict_schema(value: Any) -> Any:
    """Providers require every object key even when Python supplies defaults."""
    if isinstance(value, list):
        return [_strict_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {
        key: _strict_schema(item) for key, item in value.items() if key != "default"
    }
    if "properties" in result:
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


class OpenAICompatibleChatModel:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None,
        timeout_seconds: float,
        temperature: float,
        max_output_tokens: int = 1024,
        prompt_caching: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        if prompt_caching:
            self._headers["anthropic-beta"] = "prompt-caching-2024-07-31"
        self._timeout = timeout_seconds
        self._temperature = temperature
        self._max_output_tokens = max_output_tokens
        self._prompt_caching = prompt_caching
        self._transport = transport

    async def complete_structured(
        self, messages: Sequence[ModelMessage], schema: dict[str, Any]
    ) -> ModelReply:
        payload = {
            "model": self.name,
            "messages": [_message(m) for m in messages],
            "temperature": 0,
            "max_tokens": self._max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "atlas_response",
                    "strict": True,
                    "schema": _strict_schema(schema),
                },
            },
        }
        body = await self._post(payload)
        try:
            return ModelReply(str(body["choices"][0]["message"]["content"]))
        except (KeyError, TypeError, IndexError) as exc:
            raise ChatModelError("Malformed structured response") from exc

    async def complete(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> ModelReply:
        payload: dict[str, Any] = {
            "model": self.name,
            "messages": [_message(message) for message in messages],
            "temperature": self._temperature,
            "max_tokens": self._max_output_tokens,
        }
        if tools:
            payload["tools"] = [tool_schema(tool) for tool in tools]
        body = await self._post(payload)
        try:
            message = body["choices"][0]["message"]
            calls = tuple(
                ToolCall(
                    id=str(call["id"]),
                    name=str(call["function"]["name"]),
                    arguments=call["function"].get("arguments") or {},
                )
                for call in message.get("tool_calls") or ()
            )
            return ModelReply(
                content=str(message.get("content") or ""), tool_calls=calls
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise ChatModelError(f"Unexpected model response: {exc}") from exc

    async def stream(
        self, messages: Sequence[ModelMessage], tools: Sequence[ToolSpec]
    ) -> AsyncIterator[str | ModelReply]:
        # Not token-streamed yet: the answer arrives in one piece. Hosted
        # providers differ in how they stream tool-call deltas.
        reply = await self.complete(messages, tools)
        if reply.content and not reply.tool_calls:
            yield reply.content
        yield reply

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport, headers=self._headers
        ) as client:
            for _ in range(ATTEMPTS):
                try:
                    response = await client.post(self._url, json=payload)
                except httpx.TimeoutException as exc:
                    raise ChatModelError("Model request timed out") from exc
                except httpx.TransportError as exc:
                    last_error = exc
                    continue
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = ChatModelError(
                        f"Model returned {response.status_code}"
                    )
                    continue
                if response.status_code != 200:
                    raise ChatModelError(
                        f"Model returned {response.status_code}: {response.text[:300]}"
                    )
                try:
                    return dict(response.json())
                except json.JSONDecodeError as exc:
                    raise ChatModelError("Model returned invalid JSON") from exc
        raise ChatModelError(f"Model unavailable: {last_error}")
