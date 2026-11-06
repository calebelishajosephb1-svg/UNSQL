"""Provider-neutral LLM client abstractions, prompt builders, and parsers (Rank 2).

Governed by D-85: The provider layer never executes SQL and never imports the engines package.
"""

from __future__ import annotations

from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
    ToolCall,
)
from unsql.providers.errors import (
    ProviderAuthError,
    ProviderBillingError,
    ProviderCancelledError,
    ProviderContextLengthError,
    ProviderError,
    ProviderFormatError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

__all__ = [
    "ChatMessage",
    "FinishReason",
    "GenerationRequest",
    "MessageRole",
    "ProviderAdapter",
    "ProviderAuthError",
    "ProviderBillingError",
    "ProviderCancelledError",
    "ProviderCapabilities",
    "ProviderContextLengthError",
    "ProviderError",
    "ProviderFormatError",
    "ProviderRateLimitError",
    "ProviderResponse",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "StreamEvent",
    "StreamEventType",
    "TokenUsage",
    "ToolCall",
]
