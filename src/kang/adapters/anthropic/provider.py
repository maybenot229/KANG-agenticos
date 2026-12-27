"""AnthropicProvider — the real `ModelProvider` adapter (D010, ADR-039).

Layer: adapters/anthropic.
Constitutional home: 04_ARCHITECTURE D010 (the `ModelProvider` port this
implements), 05_AGENTS §9 ("Via Model Router only... direct provider
SDK access is architecturally absent from the runtime" — `Router` is
the only caller of this class), 10_SECURITY SEC-011 (the API key comes
from `CredentialStore`, requested by name, held only for this call's
own duration — never cached on the instance, never logged).

Structured output (`response_schema`) is NOT implemented this slice —
ADR-039 D3: D010's own "invalid output → bounded retry → typed failure"
discipline needs its own design (a tool schema built from the Pydantic
model, forced `tool_choice`, parsing the tool-use block, the retry loop
itself), and nothing calls this adapter with one yet (the Router isn't
wired into `Core` at all — ADR-038 D1). Passing one raises
`NotImplementedError` loudly, never a silent ignore of the request.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import anthropic

from kang.domain.ports.credentials import CredentialNotFound, CredentialStore
from kang.domain.ports.model_provider import (
    EmbeddingResult,
    ModelResult,
    ProviderRefused,
    ProviderTimedOut,
    ProviderUnavailable,
    TaskSpec,
)

__all__ = ["AnthropicProvider"]

CREDENTIAL_NAME = "kang.model_provider.anthropic"

# Raised from 4096 with the move to models that always think (ADR-061 D5):
# thinking counts against this limit, so a low one can end a reply before
# its first visible word. It also bounds one call's output cost (D2).
MAX_TOKENS = 16_000

# The bound ADR-044 D6 rests its blocking exception on (chat's timeout_s=60,
# retry=0). The SDK's own defaults are 600 s and two silent retries, and
# `chat.send` holds the write-executor while it waits, so without this a hung
# provider stops the whole Core for up to half an hour. Every caller today is
# chat; a second one with a different timeout_s needs it carried by TaskSpec.
CALL_TIMEOUT_S = 60
MAX_RETRIES = 0

# The bound ADR-044 D6 rests its blocking exception on (chat's timeout_s=60,
# retry=0). The SDK's own defaults are 600 s and two silent retries, and
# `chat.send` holds the write-executor while it waits, so without this a hung
# provider stops the whole Core for up to half an hour. Every caller today is
# chat; a second one with a different timeout_s needs it carried by TaskSpec.
CALL_TIMEOUT_S = 60
MAX_RETRIES = 0

# SDK exceptions that mean "this specific request or credential is the
# problem" — never retried, never advances the Router's fallback chain
# (ADR-039 D3: trying a different provider doesn't fix a malformed
# request or a bad key on THIS one). Everything else — including any
# anthropic.AnthropicError subtype not named here — falls to
# ProviderUnavailable, the safer default when this adapter genuinely
# doesn't recognize what went wrong.
_REFUSAL_ERRORS = (
    anthropic.BadRequestError,
    anthropic.AuthenticationError,
    anthropic.PermissionDeniedError,
    anthropic.NotFoundError,
    anthropic.ConflictError,
    anthropic.UnprocessableEntityError,
    anthropic.RequestTooLargeError,
)


@dataclass(frozen=True)
class _Price:
    """$ per million tokens. `long_*` apply to the whole request once its
    prompt passes `_LONG_PROMPT_TOKENS`; None means one price at any size."""

    tokens_in: float
    tokens_out: float
    long_in: float | None = None
    long_out: float | None = None


_LONG_PROMPT_TOKENS = 100_000

# An adapter-owned SNAPSHOT, not authoritative (ADR-039 D3). Read from
# https://platform.claude.com/docs/en/about-claude/pricing on 2026-12-27;
# check it again whenever a model in providers.toml changes, because the
# budget gate trusts these numbers. A model missing here is refused before
# it is called (ADR-061 D2), never costed at a guess.
_PRICES = {
    "claude-opus-5-6": _Price(4.0, 20.0),
    "claude-opus-5-5": _Price(4.0, 20.0),
    "claude-sonnet-5-6": _Price(2.0, 10.0),
    "claude-haiku-5-5": _Price(0.10, 0.50, long_in=0.50, long_out=2.50),
}

# Tokens the API adds around the prompt (message framing): a generous
# allowance for the worst case, not a measurement.
_FRAMING_TOKENS = 100


def _cost_usd(model: str, tokens_in: int, tokens_out: int) -> float | None:
    price = _PRICES.get(model)
    if price is None:
        return None
    rate_in, rate_out = price.tokens_in, price.tokens_out
    if price.long_in is not None and tokens_in > _LONG_PROMPT_TOKENS:
        rate_in, rate_out = price.long_in, price.long_out or rate_out
    return (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000


class AnthropicProvider:
    """`ModelProvider` over the official `anthropic` SDK. The API key is
    fetched fresh from `CredentialStore` on every call (SEC-011: never
    cached) — a genuinely new client per call, not a persistent one
    holding the key in memory between calls."""

    def __init__(self, credentials: CredentialStore) -> None:
        self._credentials = credentials

    def worst_case_cost_usd(self, model: str, input_text: str) -> float | None:
        """ADR-061 D2: a token is at least one byte of text, so the UTF-8
        length bounds the input; `MAX_TOKENS` bounds the output."""
        input_bound = len(input_text.encode("utf-8")) + _FRAMING_TOKENS
        return _cost_usd(model, input_bound, MAX_TOKENS)

    def call(
        self,
        spec: TaskSpec,
        model: str,
        prompt: str,
        response_schema: type | None = None,
    ) -> ModelResult:
        if response_schema is not None:
            raise NotImplementedError(
                "AnthropicProvider does not implement response_schema "
                "(structured output) yet — text-only this slice, ADR-039 D3"
            )
        try:
            api_key = self._credentials.get(CREDENTIAL_NAME)
        except CredentialNotFound as exc:
            # Not one of the port's three declared errors, and
            # deliberately not left to propagate as its own type: a
            # missing/misconfigured credential means THIS provider
            # can't serve the request right now, same shape as a
            # provider being unreachable — ProviderUnavailable lets the
            # Router's fallback chain do its job (D010: "provider down
            # -> next in chain") instead of the whole route() call
            # crashing on an exception type it doesn't expect.
            raise ProviderUnavailable(str(exc)) from exc
        client = anthropic.Anthropic(
            api_key=api_key, timeout=CALL_TIMEOUT_S, max_retries=MAX_RETRIES
        )
        started = time.monotonic()
        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                messages=[{"role": "user", "content": prompt}],
            )
        except _REFUSAL_ERRORS as exc:
            raise ProviderRefused(str(exc)) from exc
        except anthropic.APITimeoutError as exc:
            raise ProviderTimedOut(
                str(exc), self.worst_case_cost_usd(model, prompt) or 0.0
            ) from exc
        except anthropic.AnthropicError as exc:
            raise ProviderUnavailable(str(exc)) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        text = "".join(block.text for block in response.content if block.type == "text")
        tokens_in = response.usage.input_tokens
        tokens_out = response.usage.output_tokens
        result = ModelResult(
            text=text,
            structured=None,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            # 0.0 only when unpriced, which the Router's budget gate refuses
            # before this method is reached (ADR-061 D2).
            cost_usd=_cost_usd(model, tokens_in, tokens_out) or 0.0,
            latency_ms=latency_ms,
        )
        if response.stop_reason == "refusal" or not text.strip():
            # An empty success would reach Kang as a blank reply (11 §9).
            raise ProviderUnavailable(
                f"{model} gave no usable answer (stop_reason={response.stop_reason})",
                billed=result,
            )
        return result

    def embed(
        self, spec: TaskSpec, model: str, texts: tuple[str, ...]
    ) -> EmbeddingResult:
        """ADR-055 D1: Anthropic offers no embedding endpoint. A chain that
        routes `embedding` here is a configuration bug — refused, so the
        Router propagates it instead of falling past it silently."""
        raise ProviderRefused(
            "AnthropicProvider has no embedding endpoint — check "
            "providers.toml's [task_class.embedding] chain (ADR-055 D1)"
        )
