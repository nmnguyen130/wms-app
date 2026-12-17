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


class GeminiProvider:
    """Async adapter for Google Gemini REST API (generateContent / streamGenerateContent)."""

    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        vision_model: str | None = None,
        base_url: str = "",
        timeout_seconds: float = 30.0,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._vision_model = vision_model or model
        self._base_url = base_url.rstrip("/") or "https://generativelanguage.googleapis.com/v1beta"
        self._timeout = timeout_seconds

    @staticmethod
    def _encode_contents(
        messages: list[LLMMessage],
    ) -> tuple[str | None, list[dict[str, Any]]]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "system":
                system_parts.append(m.content)
            elif m.role == "user":
                contents.append({"role": "user", "parts": [{"text": m.content}]})
            elif m.role == "assistant":
                parts: list[dict[str, Any]] = []
                if m.content:
                    parts.append({"text": m.content})
                for tc in m.tool_calls:
                    parts.append({"functionCall": {"name": tc.name, "args": tc.arguments}})
                contents.append({"role": "model", "parts": parts or [{"text": ""}]})
            elif m.role == "tool":
                try:
                    parsed = json.loads(m.content) if m.content else {}
                except json.JSONDecodeError:
                    parsed = {"result": m.content}
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m.tool_name or "tool",
                                    "response": {"result": parsed},
                                }
                            }
                        ],
                    }
                )
        system_instruction = "\n\n".join(system_parts) if system_parts else None
        return system_instruction, contents

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        tools: list[ToolSpec] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        system_instruction, contents = self._encode_contents(messages)
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            },
        }
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.parameters,
                        }
                        for t in tools
                    ]
                }
            ]

        url = f"{self._base_url}/models/{self._model}:generateContent"
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, params={"key": self._api_key}, json=body)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Gemini request failed: {exc}") from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        return self._parse_response(data, self._model, latency_ms)

    async def stream(
        self,
        messages: list[LLMMessage],
        *,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> AsyncIterator[str]:
        system_instruction, contents = self._encode_contents(messages)
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
        }
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

        url = f"{self._base_url}/models/{self._model}:streamGenerateContent"
        try:
            async with (
                httpx.AsyncClient(timeout=self._timeout) as client,
                client.stream(
                    "POST", url, params={"alt": "sse", "key": self._api_key}, json=body
                ) as resp,
            ):
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        data = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    for cand in data.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            if "text" in part:
                                yield str(part["text"])
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Gemini stream failed: {exc}") from exc

    async def vision(self, request: VisionInput) -> LLMResponse:
        b64 = base64.b64encode(request.data).decode("ascii")
        body: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": request.prompt},
                        {"inlineData": {"mimeType": request.mime_type, "data": b64}},
                    ],
                }
            ],
            "generationConfig": {
                "maxOutputTokens": request.max_tokens,
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        if request.system_prompt:
            body["systemInstruction"] = {"parts": [{"text": request.system_prompt}]}

        url = f"{self._base_url}/models/{self._vision_model}:generateContent"
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, params={"key": self._api_key}, json=body)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Gemini vision request failed: {exc}") from exc

        latency_ms = int((time.monotonic() - t0) * 1000)
        return self._parse_response(data, self._vision_model, latency_ms)

    def _parse_response(self, data: dict[str, Any], model: str, latency_ms: int) -> LLMResponse:
        candidates = data.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if "text" in part:
                texts.append(str(part["text"]))
            if "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    ToolCall(
                        id=f"gemini-call-{idx}",
                        name=str(fc.get("name") or ""),
                        arguments=dict(fc.get("args") or {}),
                    )
                )
        usage = data.get("usageMetadata") or {}
        return LLMResponse(
            content="".join(texts),
            model=model,
            provider=self.name,
            tool_calls=tool_calls,
            prompt_tokens=int(usage.get("promptTokenCount") or 0),
            completion_tokens=int(usage.get("candidatesTokenCount") or 0),
            latency_ms=latency_ms,
        )
