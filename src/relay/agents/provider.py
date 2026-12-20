"""Optional external LLM provider adapter (disabled by default; offline-safe)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from relay.contracts.action import ActionRequest
from relay.contracts.observation import AgentObservation
from relay.engine.runner import AgentProviderError
from relay.tools.registry import ToolRegistry, default_tool_registry

TransportFn = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


def external_providers_enabled() -> bool:
    """External network providers are strictly opt-in via environment variable."""
    return os.environ.get("RELAY_ENABLE_EXTERNAL_PROVIDERS", "false").lower() in {
        "1",
        "true",
        "yes",
    }


def _default_http_transport(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise AgentProviderError(f"External provider HTTP failure: {exc}") from exc


class OpenAICompatibleProviderAgent:
    """Optional tool-calling agent adapter for OpenAI-compatible chat completions APIs.

    Never makes network requests unless RELAY_ENABLE_EXTERNAL_PROVIDERS=true or an
    explicit offline mock transport is injected for testing.
    """

    def __init__(
        self,
        *,
        model_id: str,
        agent_id: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 512,
        registry: ToolRegistry | None = None,
        transport: TransportFn | None = None,
    ) -> None:
        self.model_id: str | None = model_id
        self.agent_id = agent_id or f"provider:{model_id}"
        self.sampling_settings: dict[str, Any] = {
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        self._base_url = (
            base_url
            or os.environ.get("RELAY_PROVIDER_BASE_URL", "https://api.openai.com/v1")
        ).rstrip("/")
        self._api_key = api_key or os.environ.get("RELAY_PROVIDER_API_KEY", "")
        self._registry = registry or default_tool_registry()
        self._transport = transport
        self._messages: list[dict[str, Any]] = []
        self._usage: dict[str, Any] = {
            "mode": "live_provider" if transport is None else "mock_provider_transport",
            "requests": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "resolved_model_id": model_id,
        }

    def next_action(self, observation: AgentObservation) -> ActionRequest:
        if self._transport is None and not external_providers_enabled():
            raise AgentProviderError(
                "External providers are disabled. Set RELAY_ENABLE_EXTERNAL_PROVIDERS=true "
                "to enable live model calls."
            )
        if self._transport is None and not self._api_key:
            raise AgentProviderError(
                "RELAY_PROVIDER_API_KEY is not set; cannot invoke external provider."
            )

        if not self._messages:
            self._messages.append(
                {
                    "role": "system",
                    "content": (
                        "You are an enterprise support agent operating in Relay. "
                        "Use only the published tools and call finish when complete."
                    ),
                }
            )
            self._messages.append({"role": "user", "content": observation.instruction})
        elif observation.last_tool is not None and observation.last_result is not None:
            self._messages.append(
                {
                    "role": "tool",
                    "name": observation.last_tool,
                    "content": observation.last_result.model_dump_json(),
                }
            )

        tools = [
            {
                "type": "function",
                "function": {
                    "name": schema["name"],
                    "description": schema["description"],
                    "parameters": schema["parameters"],
                },
            }
            for schema in self._registry.export_schemas(observation.allowed_tools)
        ]
        payload = {
            "model": self.model_id,
            "messages": self._messages,
            "tools": tools,
            "temperature": self.sampling_settings["temperature"],
            "max_tokens": self.sampling_settings["max_tokens"],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        transport = self._transport or _default_http_transport
        raw = transport(f"{self._base_url}/chat/completions", headers, payload)

        self._usage["requests"] += 1
        if isinstance(raw.get("model"), str):
            self.model_id = raw["model"]
            self._usage["resolved_model_id"] = raw["model"]
        usage = raw.get("usage") or {}
        self._usage["prompt_tokens"] += int(usage.get("prompt_tokens", 0))
        self._usage["completion_tokens"] += int(usage.get("completion_tokens", 0))
        self._usage["total_tokens"] += int(usage.get("total_tokens", 0))

        try:
            message = raw["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AgentProviderError(f"Malformed provider response: {exc}") from exc

        self._messages.append(message)
        tool_calls = message.get("tool_calls") or []
        if tool_calls:
            fn = tool_calls[0]["function"]
            raw_args = fn.get("arguments", "{}")
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            return ActionRequest(tool=fn["name"], arguments=args)

        content = str(message.get("content") or "").strip() or "Completed."
        return ActionRequest(tool="finish", arguments={"answer": content})

    def usage_summary(self) -> dict[str, Any]:
        return dict(self._usage)
