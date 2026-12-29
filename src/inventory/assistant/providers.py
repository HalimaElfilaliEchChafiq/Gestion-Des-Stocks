"""Language models that can choose a function: a local Ollama server or an OpenAI-compatible one."""

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from django.conf import settings

Message = dict[str, Any]
HTTP_ERROR = 400
# The first try is repeatable. A small model sometimes writes a function call that the server cannot
# read, and would write the same one again, so the next tries are allowed to vary.
RETRY_TEMPERATURES = (0.0, 0.4, 0.7)


class ProviderError(Exception):
    """The model did not answer."""


@dataclass(frozen=True, slots=True)
class Call:
    """A function chosen by the model."""

    name: str
    arguments: dict[str, Any]
    id: str = ""


@dataclass(frozen=True, slots=True)
class Reply:
    """What the model said and which functions it wants."""

    text: str
    calls: list[Call] = field(default_factory=list)


class Provider(Protocol):
    """A model that can call functions."""

    @property
    def name(self) -> str:
        """Name shown under the answer."""
        ...

    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        """Answer the conversation."""
        ...


def _post(url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    try:
        response = httpx.post(url, json=body, headers=headers, timeout=settings.ASSISTANT_TIMEOUT)
        if response.status_code >= HTTP_ERROR:
            raise ProviderError(f"The language model answered with status {response.status_code}.")
        data = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise ProviderError("The language model cannot be reached.") from error
    if not isinstance(data, dict):
        raise ProviderError("The language model sent an unexpected answer.")
    return data


def _arguments(value: Any) -> dict[str, Any]:
    """Arguments arrive as an object or as a JSON text, depending on the server."""
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return {"unreadable": value[:80]}
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True, slots=True)
class Ollama:
    """Ollama, through its own API, because only that one can switch the reasoning text off."""

    name: str
    base_url: str

    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        """Answer the conversation."""
        sent = [
            {
                "role": m["role"],
                "content": m["content"],
                **({"tool_name": m["name"]} if m["role"] == "tool" else {}),
                **(
                    {
                        "tool_calls": [
                            {"function": {"name": c.name, "arguments": c.arguments}}
                            for c in m["calls"]
                        ]
                    }
                    if m.get("calls")
                    else {}
                ),
            }
            for m in messages
        ]
        start = time.monotonic()
        for temperature in RETRY_TEMPERATURES[:-1]:
            try:
                reply = self._ask(sent, tools, temperature)
            except ProviderError:
                # A quick failure may be bad luck. After a long wait, another try only blocks.
                if time.monotonic() - start > settings.ASSISTANT_TIMEOUT / 3:
                    raise
                continue
            if reply.text or reply.calls:
                return reply
        return self._ask(sent, tools, RETRY_TEMPERATURES[-1])

    def _ask(
        self, messages: list[Message], tools: list[dict[str, Any]], temperature: float
    ) -> Reply:
        body = {
            "model": self.name,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            # Some models ship with a penalty on repeated words, which spoils exact function calls.
            "options": {
                "temperature": temperature,
                "seed": 7,
                "presence_penalty": 0,
                "num_ctx": 8192,
                "num_predict": 400,
            },
        }
        message = _post(f"{self.base_url}/api/chat", body, {}).get("message") or {}
        calls = [
            Call(str(c["function"].get("name")), _arguments(c["function"].get("arguments")))
            for c in message.get("tool_calls") or []
            if isinstance(c.get("function"), dict)
        ]
        return Reply(str(message.get("content") or "").strip(), calls)


@dataclass(frozen=True, slots=True)
class OpenAICompatible:
    """Any server with the `/v1/chat/completions` interface: llama.cpp, vLLM or a cloud service."""

    name: str
    base_url: str
    api_key: str = field(default="", repr=False)

    def chat(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        """Answer the conversation."""
        sent = [
            {
                "role": m["role"],
                "content": m["content"],
                **({"tool_call_id": m["id"]} if m["role"] == "tool" else {}),
                **(
                    {
                        "tool_calls": [
                            {
                                "id": c.id,
                                "type": "function",
                                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                            }
                            for c in m["calls"]
                        ]
                    }
                    if m.get("calls")
                    else {}
                ),
            }
            for m in messages
        ]
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body = {"model": self.name, "messages": sent, "tools": tools, "temperature": 0}
        choices = _post(f"{self.base_url}/v1/chat/completions", body, headers).get("choices")
        if not choices:
            raise ProviderError("The language model sent an empty answer.")
        message = choices[0].get("message") or {}
        calls = [
            Call(
                str(c["function"].get("name")),
                _arguments(c["function"].get("arguments")),
                str(c.get("id") or f"call_{i}"),
            )
            for i, c in enumerate(message.get("tool_calls") or [])
            if isinstance(c.get("function"), dict)
        ]
        return Reply(str(message.get("content") or "").strip(), calls)


def configured() -> Provider | None:
    """Model chosen in the settings, or None for the built-in question matcher."""
    base = settings.ASSISTANT_BASE_URL.rstrip("/")
    match settings.ASSISTANT_PROVIDER:
        case "builtin":
            return None
        case "ollama":
            return Ollama(settings.ASSISTANT_MODEL, base)
        case "openai":
            return OpenAICompatible(settings.ASSISTANT_MODEL, base, settings.ASSISTANT_API_KEY)
        case other:
            raise ProviderError(f"Unknown ASSISTANT_PROVIDER {other!r}.")
