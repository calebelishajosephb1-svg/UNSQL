"""Base abstract provider adapter and token estimation contracts (D-85, D-86, D-87).

Enforces:
- Inward dependency hierarchy: Never imports or interacts with unsql.engines (D-85).
- Never executes SQL (D-85).
- Canonical token estimation formula (D-87): characters / 3 rounded up with 20% margin.
- Generation and streaming interfaces.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Iterator

from unsql.domain.redaction import Redactor
from unsql.providers.contracts import (
    FinishReason,
    GenerationRequest,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
)
from unsql.providers.errors import ProviderFormatError


class ProviderAdapter(ABC):
    """Abstract interface satisfied by all LLM provider backends."""

    provider_name: str
    model_name: str
    capabilities: ProviderCapabilities

    @abstractmethod
    def generate(self, request: GenerationRequest) -> ProviderResponse:
        """Execute a non-streaming completion request."""
        ...

    @abstractmethod
    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        """Execute a streaming completion request yielding incremental deltas."""
        ...

    def generate_complete(self, request: GenerationRequest) -> ProviderResponse:
        """Require a completed text response before parsing a proposal."""
        redactor = getattr(self, "redactor", None) or Redactor()
        messages = [
            message.model_copy(update={"content": redactor.scrub_string(message.content)})
            for message in request.messages
        ]
        response = self.generate(request.model_copy(update={"messages": messages}))
        if response.finish_reason != FinishReason.STOP:
            raise ProviderFormatError(
                f"Model response did not complete normally ({response.finish_reason.value})."
            )
        if redactor.scrub_string(response.content) != response.content:
            raise ProviderFormatError("Model response contained a credential and was rejected.")
        return response

    def estimate_tokens(self, text: str) -> int:
        """Estimate token count from character length (D-87).

        D-87 specifies:
        Token estimation is characters / 3 rounded up, a deliberate over-estimate,
        with a 20 percent safety margin.
        Formula: ceil(ceil(len(text) / 3) * 1.2)
        """
        if not text:
            return 0
        raw_estimate = math.ceil(len(text) / 3.0)
        with_margin = math.ceil(raw_estimate * 1.2)
        return with_margin
