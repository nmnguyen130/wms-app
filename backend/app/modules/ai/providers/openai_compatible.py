import base64
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.errors import ServiceUnavailableError
from app.modules.ai.providers.base import (
    LLMMessage,
    LLMResponse,
    ToolCall,
    ToolSpec,
    VisionInput,
)


class OpenAICompatibleProvider:
    """Async adapter for OpenAI, Azure OpenAI, vLLM, and Ollama compatible APIs."""

    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        vision_model: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/") or "https://api.openai.com/v1"
        self._api_key = api_key
        self._model = model
        self._vision_model = vision_model or model
        self._timeout = timeout_seconds

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    @staticmethod
    def _encode_messages(messages: list[LLMMessage]) -> list[dict[str, Any]]:
        encoded: list[dict[str, Any]] = []
        for m in messages:
            item: dict[str, Any] = {"role": m.role, "content": m.content}
            if m.tool_call_id:
                item["tool_call_id"] = m.tool_call_id
            if m.tool_name:
                item["name"] = m.tool_name
            if m.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    }
                    for tc in m.tool_calls
                ]
            encoded.append(item)
        return encoded

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        tools: list[ToolSpec] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": self._encode_messages(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"AI provider request failed: {exc}") from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls: list[ToolCall] = []
        for raw_tc in msg.get("tool_calls") or []:
            fn = raw_tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(
                ToolCall(
                    id=str(raw_tc.get("id") or ""),
                    name=str(fn.get("name") or ""),
                    arguments=args,
                )
            )
        usage = data.get("usage") or {}
        return LLMResponse(
            content=str(msg.get("content") or ""),
            model=str(data.get("model") or self._model),
            provider=self.name,
            tool_calls=tool_calls,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency_ms=latency_ms,
        )

    async def stream(
        self,
        messages: list[LLMMessage],
        *,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        payload = {
            "model": self._model,
            "messages": self._encode_messages(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        try:
            async with (
                httpx.AsyncClient(timeout=self._timeout) as client,
                client.stream(
                    "POST",
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                ) as resp,
            ):
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    chunk = line[6:].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        data = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    delta = ((data.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if delta:
                        yield str(delta)
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"AI provider stream failed: {exc}") from exc

    async def vision(self, request: VisionInput) -> LLMResponse:
        b64 = base64.b64encode(request.data).decode("ascii")
        messages: list[dict[str, Any]] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": request.prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{request.mime_type};base64,{b64}"},
                    },
                ],
            }
        )
        payload = {
            "model": self._vision_model,
            "messages": messages,
            "max_tokens": request.max_tokens,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"AI vision request failed: {exc}") from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        msg = ((data.get("choices") or [{}])[0]).get("message") or {}
        usage = data.get("usage") or {}
        return LLMResponse(
            content=str(msg.get("content") or ""),
            model=str(data.get("model") or self._vision_model),
            provider=self.name,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency_ms=latency_ms,
        )
