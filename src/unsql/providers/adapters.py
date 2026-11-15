"""Concrete provider adapters for OpenAI-compatible and Anthropic endpoints.

Enforces:
- Architectural boundary: Never imports the engines package or executes SQL (D-85).
- Shared credential redactor scrubbing all outgoing errors and exceptions (D-161).
- Canonical token estimation formula (D-87).
- Bounded network timeouts (D-86).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from unsql.domain.redaction import MIN_SECRET_LENGTH, Redactor
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    FinishReason,
    GenerationRequest,
    MessageRole,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderFormatError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

# Standard HTTP status code constants
HTTP_OK = 200
HTTP_UNAUTHORIZED = 401
HTTP_PAYMENT_REQUIRED = 402
HTTP_FORBIDDEN = 403
HTTP_REQUEST_TIMEOUT = 408
HTTP_TOO_MANY_REQUESTS = 429
HTTP_INTERNAL_SERVER_ERROR = 500
HTTP_BAD_GATEWAY = 502
HTTP_SERVICE_UNAVAILABLE = 503
HTTP_GATEWAY_TIMEOUT = 504
HTTP_OVERLOADED = 529

_OPENAI_FINISH_REASONS = {
    "stop": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "tool_calls": FinishReason.TOOL_CALLS,
    "function_call": FinishReason.TOOL_CALLS,
}
_ANTHROPIC_FINISH_REASONS = {
    "end_turn": FinishReason.STOP,
    "stop_sequence": FinishReason.STOP,
    "max_tokens": FinishReason.LENGTH,
    "tool_use": FinishReason.TOOL_CALLS,
}


def _map_http_error(
    status_code: int,
    body_text: str,
    headers: httpx.Headers,
    redactor: Redactor,
) -> Exception:
    """Map HTTP status codes and error payloads into the provider error taxonomy."""
    scrubbed_msg = redactor.scrub_string(body_text)

    # Check for billing / quota keywords in body
    lower_body = body_text.lower()
    if (
        status_code == HTTP_PAYMENT_REQUIRED
        or "insufficient_quota" in lower_body
        or "billing" in lower_body
    ):
        return ProviderBillingError(
            message=f"Provider billing or quota error ({status_code}): {scrubbed_msg}",
            details={"status_code": status_code, "body": scrubbed_msg},
        )

    if status_code in (HTTP_UNAUTHORIZED, HTTP_FORBIDDEN):
        return ProviderAuthError(
            message=f"Provider authentication failed ({status_code}): {scrubbed_msg}",
            details={"status_code": status_code, "body": scrubbed_msg},
        )

    if status_code == HTTP_TOO_MANY_REQUESTS:
        retry_after: float | None = None
        raw_header = headers.get("retry-after")
        if raw_header:
            try:
                retry_after = float(raw_header)
            except ValueError:
                retry_after = None
        return ProviderRateLimitError(
            message=f"Provider rate limit exceeded ({status_code}): {scrubbed_msg}",
            retry_after=retry_after,
            details={"status_code": status_code, "body": scrubbed_msg},
        )

    if status_code in (HTTP_REQUEST_TIMEOUT, HTTP_GATEWAY_TIMEOUT):
        return ProviderTimeoutError(
            message=f"Provider request timed out ({status_code}): {scrubbed_msg}",
            details={"status_code": status_code, "body": scrubbed_msg},
        )

    if status_code in (
        HTTP_INTERNAL_SERVER_ERROR,
        HTTP_BAD_GATEWAY,
        HTTP_SERVICE_UNAVAILABLE,
        HTTP_OVERLOADED,
    ):
        return ProviderUnavailableError(
            message=f"Provider temporarily unavailable ({status_code}): {scrubbed_msg}",
            details={"status_code": status_code, "body": scrubbed_msg},
        )

    return ProviderUnavailableError(
        message=f"Provider returned unexpected HTTP {status_code}: {scrubbed_msg}",
        details={"status_code": status_code, "body": scrubbed_msg},
    )


class OpenAICompatibleAdapter(ProviderAdapter):
    """Adapter for OpenAI-compatible REST endpoints (NVIDIA, OpenRouter, vLLM, Ollama, OpenAI)."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        provider_name: str = "openai-compatible",
        model_name: str = "",
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        custom_headers: dict[str, str] | None = None,
        capabilities: ProviderCapabilities | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.custom_headers = custom_headers or {}
        self.capabilities = capabilities or ProviderCapabilities(
            supports_structured_output=True,
            supports_json_mode=True,
            supports_tools=True,
            supports_streaming=True,
            max_context_tokens=128000,
            max_output_tokens=4096,
        )
        self.transport = transport
        self.redactor = Redactor()
        if self.api_key and len(self.api_key) >= MIN_SECRET_LENGTH:
            self.redactor.add_secret(self.api_key)

    def _build_client(self, timeout_seconds: float) -> httpx.Client:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            **self.custom_headers,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        timeout = httpx.Timeout(
            connect=10.0,
            read=timeout_seconds,
            write=10.0,
            pool=10.0,
        )
        return httpx.Client(
            headers=headers,
            timeout=timeout,
            transport=self.transport,
        )

    def _build_payload(self, request: GenerationRequest) -> dict[str, Any]:
        messages_payload: list[dict[str, Any]] = [
            {"role": msg.role.value, "content": msg.content} for msg in request.messages
        ]
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages_payload,
            "temperature": request.temperature,
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.stream:
            payload["stream"] = True

        if request.response_schema is not None:
            if self.provider_name == "nvidia" or "nemotron" in self.model_name.lower():
                payload["response_format"] = {"type": "json_object"}
            else:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "unsql_structured_response",
                        "schema": request.response_schema,
                    },
                }
        elif request.tools:
            payload["tools"] = request.tools

        return payload

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        """Execute a non-streaming completion request."""
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(request)

        timeout = request.timeout_seconds
        max_attempts = 4
        response = None
        for attempt in range(max_attempts):
            try:
                with self._build_client(timeout) as client:
                    response = client.post(url, json=payload)
                if response.status_code in (429, 502, 503, 504) and attempt < max_attempts - 1:
                    if isinstance(
                        _map_http_error(
                            response.status_code, response.text, response.headers, self.redactor
                        ),
                        ProviderBillingError,
                    ):
                        break
                    retry_wait = 3.0 * (attempt + 1)
                    time.sleep(retry_wait)
                    continue
                break
            except httpx.TimeoutException as exc:
                if attempt < max_attempts - 1:
                    time.sleep(1.0)
                    continue
                scrubbed = self.redactor.scrub_string(str(exc))
                raise ProviderTimeoutError(
                    message=f"Request to {self.provider_name} timed out: {scrubbed}"
                ) from exc
            except httpx.NetworkError as exc:
                if attempt < max_attempts - 1:
                    time.sleep(2.0)
                    continue
                scrubbed = self.redactor.scrub_string(str(exc))
                raise ProviderUnavailableError(
                    message=f"Network error connecting to {self.provider_name}: {scrubbed}"
                ) from exc

        if response is None:
            raise ProviderUnavailableError(f"No response received from {self.provider_name}")

        if response.status_code != HTTP_OK:
            raise _map_http_error(
                response.status_code,
                response.text,
                response.headers,
                self.redactor,
            )

        data = response.json()
        choices = data.get("choices", [])
        if not choices:
            return ProviderResponse(
                content="",
                finish_reason=FinishReason.STOP,
                model=self.model_name,
                raw_response=data,
            )

        choice = choices[0]
        msg = choice.get("message", {})
        raw_content = msg.get("content") or ""

        finish_reason = _OPENAI_FINISH_REASONS.get(choice.get("finish_reason"), FinishReason.ERROR)

        usage_data = data.get("usage")
        if usage_data:
            usage = TokenUsage(
                prompt_tokens=int(usage_data.get("prompt_tokens", 0)),
                completion_tokens=int(usage_data.get("completion_tokens", 0)),
                total_tokens=int(usage_data.get("total_tokens", 0)),
                estimated=False,
            )
        else:
            prompt_chars = sum(len(m.content) for m in request.messages)
            est_prompt = self.estimate_tokens(str(prompt_chars))
            est_comp = self.estimate_tokens(raw_content)
            usage = TokenUsage(
                prompt_tokens=est_prompt,
                completion_tokens=est_comp,
                total_tokens=est_prompt + est_comp,
                estimated=True,
            )

        return ProviderResponse(
            content=raw_content,
            finish_reason=finish_reason,
            usage=usage,
            model=data.get("model", self.model_name),
            raw_response=data,
        )

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        """Execute a streaming completion request yielding incremental deltas."""
        url = f"{self.base_url}/chat/completions"
        request_copy = request.model_copy(update={"stream": True})
        payload = self._build_payload(request_copy)

        client = self._build_client(request.timeout_seconds)
        try:
            with client, client.stream("POST", url, json=payload) as response:
                if response.status_code != HTTP_OK:
                    body_bytes = response.read()
                    raise _map_http_error(
                        response.status_code,
                        body_bytes.decode("utf-8", errors="replace"),
                        response.headers,
                        self.redactor,
                    )

                for line in response.iter_lines():
                    line_stripped = line.strip()
                    if not line_stripped or line_stripped.startswith(":"):
                        continue
                    if not line_stripped.startswith("data:"):
                        continue

                    data_str = line_stripped[5:].strip()
                    if data_str == "[DONE]":
                        break

                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    choices = chunk.get("choices", [])
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta", {})
                    content_piece = delta.get("content")
                    if content_piece:
                        yield StreamEvent(
                            event_type=StreamEventType.TEXT_DELTA,
                            delta=content_piece,
                        )

                    finish_str = choice.get("finish_reason")
                    if finish_str:
                        yield StreamEvent(
                            event_type=StreamEventType.FINISH,
                            finish_reason=_OPENAI_FINISH_REASONS.get(
                                finish_str, FinishReason.ERROR
                            ),
                        )
                        return
                raise ProviderFormatError("Provider stream ended before a completion reason.")
        except httpx.TimeoutException as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderTimeoutError(
                message=f"Stream from {self.provider_name} timed out: {scrubbed}"
            ) from exc
        except httpx.NetworkError as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderUnavailableError(
                message=f"Network error in stream from {self.provider_name}: {scrubbed}"
            ) from exc


class AnthropicAdapter(ProviderAdapter):
    """Adapter for Anthropic Messages API (Claude models) (D-85)."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        api_key: str = "",
        model_name: str = "claude-3-5-sonnet-20241022",
        base_url: str = "https://api.anthropic.com/v1",
        custom_headers: dict[str, str] | None = None,
        capabilities: ProviderCapabilities | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider_name = "anthropic"
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.custom_headers = custom_headers or {}
        self.capabilities = capabilities or ProviderCapabilities(
            supports_structured_output=False,
            supports_json_mode=False,
            supports_tools=True,
            supports_streaming=True,
            max_context_tokens=200000,
            max_output_tokens=4096,
        )
        self.transport = transport
        self.redactor = Redactor()
        if self.api_key and len(self.api_key) >= MIN_SECRET_LENGTH:
            self.redactor.add_secret(self.api_key)

    def _build_client(self, timeout_seconds: float) -> httpx.Client:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
            **self.custom_headers,
        }
        if self.api_key:
            headers["x-api-key"] = self.api_key

        timeout = httpx.Timeout(
            connect=10.0,
            read=timeout_seconds,
            write=10.0,
            pool=10.0,
        )
        return httpx.Client(
            headers=headers,
            timeout=timeout,
            transport=self.transport,
        )

    def _build_payload(self, request: GenerationRequest) -> dict[str, Any]:
        system_content: str | None = None
        user_messages: list[dict[str, Any]] = []

        for msg in request.messages:
            if msg.role == MessageRole.SYSTEM:
                system_content = msg.content
            else:
                user_messages.append({"role": msg.role.value, "content": msg.content})

        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": user_messages,
            "max_tokens": request.max_tokens or 4096,
            "temperature": request.temperature,
        }
        if system_content is not None:
            payload["system"] = system_content

        if request.stream:
            payload["stream"] = True

        return payload

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        """Execute a non-streaming completion request."""
        url = f"{self.base_url}/messages"
        payload = self._build_payload(request)

        try:
            with self._build_client(request.timeout_seconds) as client:
                response = client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderTimeoutError(
                message=f"Request to Anthropic timed out: {scrubbed}"
            ) from exc
        except httpx.NetworkError as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderUnavailableError(
                message=f"Network error connecting to Anthropic: {scrubbed}"
            ) from exc

        if response.status_code != HTTP_OK:
            raise _map_http_error(
                response.status_code,
                response.text,
                response.headers,
                self.redactor,
            )

        data = response.json()
        content_blocks = data.get("content", [])
        text_parts: list[str] = [
            block.get("text", "") for block in content_blocks if block.get("type") == "text"
        ]
        text_content = "".join(text_parts)

        finish_reason = _ANTHROPIC_FINISH_REASONS.get(data.get("stop_reason"), FinishReason.ERROR)

        usage_data = data.get("usage", {})
        prompt_tokens = int(usage_data.get("input_tokens", 0))
        comp_tokens = int(usage_data.get("output_tokens", 0))
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=comp_tokens,
            total_tokens=prompt_tokens + comp_tokens,
            estimated=False,
        )

        return ProviderResponse(
            content=text_content,
            finish_reason=finish_reason,
            usage=usage,
            model=data.get("model", self.model_name),
            raw_response=data,
        )

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        """Execute a streaming completion request yielding incremental deltas."""
        url = f"{self.base_url}/messages"
        request_copy = request.model_copy(update={"stream": True})
        payload = self._build_payload(request_copy)

        client = self._build_client(request.timeout_seconds)
        finish_reason: FinishReason | None = None
        try:
            with client, client.stream("POST", url, json=payload) as response:
                if response.status_code != HTTP_OK:
                    body_bytes = response.read()
                    raise _map_http_error(
                        response.status_code,
                        body_bytes.decode("utf-8", errors="replace"),
                        response.headers,
                        self.redactor,
                    )

                for line in response.iter_lines():
                    line_stripped = line.strip()
                    if not line_stripped or line_stripped.startswith(":"):
                        continue
                    if not line_stripped.startswith("data:"):
                        continue

                    data_str = line_stripped[5:].strip()
                    try:
                        event_data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    event_type_str = event_data.get("type")
                    if event_type_str == "content_block_delta":
                        delta = event_data.get("delta", {})
                        if delta.get("type") == "text_delta":
                            yield StreamEvent(
                                event_type=StreamEventType.TEXT_DELTA,
                                delta=delta.get("text", ""),
                            )
                    elif event_type_str == "message_delta":
                        delta = event_data.get("delta", {})
                        stop_reason_str = delta.get("stop_reason")
                        if stop_reason_str:
                            finish_reason = _ANTHROPIC_FINISH_REASONS.get(
                                stop_reason_str, FinishReason.ERROR
                            )
                    elif event_type_str == "message_stop" and finish_reason is not None:
                        yield StreamEvent(
                            event_type=StreamEventType.FINISH,
                            finish_reason=finish_reason,
                        )
                        return
                raise ProviderFormatError("Provider stream ended before a completion reason.")
        except httpx.TimeoutException as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderTimeoutError(
                message=f"Stream from Anthropic timed out: {scrubbed}"
            ) from exc
        except httpx.NetworkError as exc:
            scrubbed = self.redactor.scrub_string(str(exc))
            raise ProviderUnavailableError(
                message=f"Network error in stream from Anthropic: {scrubbed}"
            ) from exc


def _load_env_keys() -> None:
    """Best-effort loader for local .env files without external dependencies."""
    search_dirs: list[Path] = [
        Path.cwd(),
        Path(__file__).resolve().parent,
        Path(__file__).resolve().parents[1],
        Path(__file__).resolve().parents[2],
        Path(__file__).resolve().parents[3],
        Path(__file__).resolve().parents[4],
        Path.home() / ".unsql",
    ]
    curr = Path.cwd()
    for _ in range(4):
        search_dirs.append(curr)
        curr = curr.parent

    seen_paths: set[Path] = set()
    for d in search_dirs:
        for env_name in (".env", ".env.test", "tests/docker/.env"):
            env_path = d / env_name
            try:
                resolved = env_path.resolve()
            except OSError:
                continue
            if resolved in seen_paths or not env_path.is_file():
                continue
            seen_paths.add(resolved)
            try:
                for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("\"'")
                    if not k or not v:
                        continue
                    if not os.environ.get(k):
                        os.environ[k] = v
                    if k.startswith("UNSQL_TEST_"):
                        std_k = k.replace("UNSQL_TEST_", "")
                        if not os.environ.get(std_k):
                            os.environ[std_k] = v
                    elif k.endswith("_KEY") or k.endswith("_DSN"):
                        test_k = f"UNSQL_TEST_{k}"
                        if not os.environ.get(test_k):
                            os.environ[test_k] = v
            except OSError:
                pass


def resolve_provider_for_model(model_name: str) -> OpenAICompatibleAdapter | None:
    """Resolve an OpenAICompatibleAdapter for a given model identifier using environment keys."""
    _load_env_keys()
    model_lower = model_name.lower().strip()

    nvidia_key = os.getenv("NVIDIA_API_KEY") or os.getenv("UNSQL_TEST_NVIDIA_API_KEY") or ""
    openrouter_key = (
        os.getenv("OPENROUTER_API_KEY") or os.getenv("UNSQL_TEST_OPENROUTER_API_KEY") or ""
    )
    openai_key = os.getenv("OPENAI_API_KEY") or ""

    if ":free" in model_lower or model_lower.startswith(("dots-studio/", "recursive/", "cohere/")):
        prov, key, url = "openrouter", openrouter_key, "https://openrouter.ai/api/v1"
    elif model_lower.startswith(("nvidia/", "stepfun-ai/", "poolside/")):
        prov, key, url = "nvidia", nvidia_key, "https://integrate.api.nvidia.com/v1"
    elif nvidia_key:
        prov, key, url = "nvidia", nvidia_key, "https://integrate.api.nvidia.com/v1"
    elif openrouter_key:
        prov, key, url = "openrouter", openrouter_key, "https://openrouter.ai/api/v1"
    elif openai_key:
        prov, key, url = "openai", openai_key, "https://api.openai.com/v1"
    else:
        return None

    if not key:
        return None

    return OpenAICompatibleAdapter(
        provider_name=prov,
        model_name=model_name,
        api_key=key,
        base_url=url,
    )
