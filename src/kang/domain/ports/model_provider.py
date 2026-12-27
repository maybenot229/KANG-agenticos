"""ModelProvider port — the Model Router's one call shape into any AI
provider (D010, ADR-038).

Layer: domain/ports. Ports own their datatypes (17 §7).
Constitutional home: 04_ARCHITECTURE D010 ("a kernel-level Model Router
behind a single `ModelProvider` port... callers declare intent, not
models... structured-output discipline: all machine-consumed outputs
are schema-validated; invalid output → bounded retry → typed failure"),
05_AGENTS §9 (`model.*`: "Via Model Router only... direct provider SDK
access is architecturally absent from the runtime" — this port is the
only door), docs/adr/038-model-router-taskspec.md D2/D3 (`TaskSpec`'s
exact four fields, this port's exact call shape, the typed-error set).

`TaskSpec.privacy_tier` reuses `sensitivity`'s exact three-value
vocabulary (06_MEMORY, 07_DATABASE §5.1) rather than inventing a fifth
enum — orthogonal to `task_class`, never inferred from it (ADR-038's
own Context finding: a `routine`-class classification call can still
carry `privacy_tier="private"` content).

ADR-055 D1 (2026-10-05): the port gains a second method, `embed`, rather
than a second port beside it — D010's "a kernel-level Model Router behind a
single `ModelProvider` port" read literally. `ModelResult` cannot carry a
vector (ADR-054 D2's own finding), so `embed` returns `EmbeddingResult`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

__all__ = [
    "BudgetRefused",
    "LATENCY_TOLERANCES",
    "PRIVACY_TIERS",
    "TASK_CLASSES",
    "EmbeddingResult",
    "ModelProvider",
    "ModelResult",
    "NoProviderAvailable",
    "ProviderRefused",
    "ProviderTimedOut",
    "ProviderUnavailable",
    "StructuredOutputInvalid",
    "TaskSpec",
]

TASK_CLASSES = ("deep_reasoning", "routine", "classification", "embedding", "private")
PRIVACY_TIERS = ("normal", "sensitive", "private")  # == sensitivity's own vocabulary
LATENCY_TOLERANCES = ("interactive", "background")


@dataclass(frozen=True)
class TaskSpec:
    """A caller's declared intent (D010: "callers declare intent, not
    models") — never a model name. `task_class="private"` is reserved
    for work that has no other honest class; it is NOT how a caller
    marks sensitive content — that is `privacy_tier`, independently
    (ADR-038 D2)."""

    task_class: str  # one of TASK_CLASSES
    privacy_tier: str  # one of PRIVACY_TIERS
    context_size: int  # approximate input tokens; the router's own estimate
    latency_tolerance: str  # one of LATENCY_TOLERANCES


@dataclass(frozen=True)
class ModelResult:
    """One provider call's outcome, shaped to write straight into a
    `model_call` row without reconstruction (07_DATABASE §5.5).
    `cost_usd` is the ADAPTER's own computation (it alone knows its
    provider's per-token pricing) — the Router relays it verbatim,
    never computes or defaults it itself (rule 8.6: a cost the Router
    cannot know is not the Router's to invent, the same discipline
    `api/schemas/invocation.py` already states for the general
    invocation ledger's own cost field)."""

    text: str | None
    structured: BaseModel | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int


@dataclass(frozen=True)
class EmbeddingResult:
    """One `embed` call's outcome (ADR-055 D1): one vector per input text,
    in input order. `model` is the model the ADAPTER actually served —
    echoed so the caller can refuse vectors from a model other than the
    `embedding_version` it is filling (DB-004: never mix spaces). The
    `model_call` ledger fields mirror `ModelResult`'s; an embedding has no
    output tokens."""

    vectors: tuple[tuple[float, ...], ...]
    model: str
    tokens_in: int
    cost_usd: float
    latency_ms: int


class ProviderUnavailable(Exception):
    """The provider could not be reached, returned a server error
    (network, 5xx), or answered with nothing usable — fallback-chain-eligible
    (D010's own "fallback chain... never a silent hang").

    `billed` (ADR-061 D5) is set when the provider charged for the attempt
    anyway, so the ledger records what it cost: a failed call that spent
    money must count against the budget."""

    def __init__(self, message: str, billed: ModelResult | None = None) -> None:
        super().__init__(message)
        self.billed = billed


class ProviderTimedOut(ProviderUnavailable):
    """No answer came in time, so whether the provider charged is unknown.
    `billed` then carries the call's worst-case cost and zero tokens (ADR-061
    D7): the budget must assume the money is gone, and the ledger's `timeout`
    outcome marks the figure as an upper bound, not a measurement."""

    def __init__(self, message: str, worst_case_usd: float) -> None:
        super().__init__(
            message,
            billed=ModelResult(
                text=None,
                structured=None,
                tokens_in=0,
                tokens_out=0,
                cost_usd=worst_case_usd,
                latency_ms=0,
            ),
        )


class ProviderRefused(Exception):
    """The provider rejected the request itself (4xx, a malformed call)
    — a caller bug, never retried and never advances the fallback chain
    (retrying a bad request against a different provider would just
    fail differently, hiding the real bug)."""


class StructuredOutputInvalid(Exception):
    """`response_schema` was given and the provider's output never
    validated against it within the adapter's own bounded retry (D010's
    "invalid output → bounded retry → typed failure"). Raised by the
    ADAPTER, never the Router — the retry itself is provider-specific."""


class NoProviderAvailable(Exception):
    """No provider in `providers.toml` can even be TRIED for this
    TaskSpec — either every candidate in its task_class's chain is
    presently circuit-broken, or (routinely, until Phase 5's local-model
    migration lands) `privacy_tier="private"` has no `local_only`
    provider configured at all. Fails closed (ADR-038 D4): never
    silently falls back to a provider that would not honor the tier.
    Distinct from every candidate being genuinely TRIED and failing —
    that propagates the last `ProviderUnavailable` instead, since a
    provider genuinely attempted and refused is a different fact than
    one never reachable to begin with."""


class BudgetRefused(NoProviderAvailable):
    """A provider was reachable, but the budget does not allow the call
    (AG-008, ADR-061 D3). The message is one sentence naming the constraint
    and where to change it (05_AGENTS §13), fit to show Kang verbatim. A
    `NoProviderAvailable`, so every caller that already degrades without a
    provider degrades here too."""


class ModelProvider(Protocol):
    """One provider's own implementation of the port — Anthropic,
    OpenAI, Ollama, or a fake (ADR-038 D1: only the fake ships this
    slice; ADR-039 adds the real Anthropic one). `Router`
    (`kernel/router/`) is the only caller; nothing else in the codebase
    may reach a provider directly.

    ADR-039 correction (2026-09-14): `call` takes `model` explicitly.
    ADR-038's original signature omitted it — the Router had nowhere to
    put `providers.toml`'s own per-entry `model` field, so a real
    adapter would have had to re-derive or hardcode a task_class→model
    mapping already declared in config, duplicating (and risking
    diverging from) the one true source. Found while building the real
    adapter, not while merely reading the ADR — fixed here rather than
    left for that adapter to work around."""

    def call(
        self,
        spec: TaskSpec,
        model: str,
        prompt: str,
        response_schema: type[BaseModel] | None,
    ) -> ModelResult:
        """Run one call against the given concrete `model` id (from
        `providers.toml`'s `ProviderEntry.model` — the Router's own
        config, never re-derived here). Raises `ProviderUnavailable` /
        `ProviderRefused` / `StructuredOutputInvalid` — never a bare
        `Exception` (D010's typed-failure discipline applies at this
        boundary, not just the API's)."""
        ...

    def worst_case_cost_usd(self, model: str, input_text: str) -> float | None:
        """ADR-061 D2: an upper bound on what one successful `call`/`embed`
        of `input_text` can cost, computed without any network. 0.0 means it
        cannot cost anything (a local provider); None means the adapter has
        no price for `model`, which the budget gate refuses rather than
        letting it spend uncounted."""
        ...

    def embed(
        self, spec: TaskSpec, model: str, texts: tuple[str, ...]
    ) -> EmbeddingResult:
        """ADR-055 D1: embed `texts` with the given concrete `model`, one
        vector per text, in order. A provider with no embedding endpoint
        raises `ProviderRefused` (a chain routing `embedding` to it is a
        configuration bug, never something to fall past silently). Same
        typed-failure set as `call`."""
        ...
