"""Model-call wiring — the composition root's Router/chat-specific slice
(ADR-044, ADR-046).

Layer: kernel/runtime, exempt from the import matrix exactly as
`composition.py`/`scheduler_wiring.py` are (17 §4.3's composition-root
exception) — registered by name in `tools/importlinter.toml`, one more
file in the same conceptual composition root, not a fourth role.

Split out of `composition.py` when this ADR's own Router/chat wiring
pushed that file past the size lint's hard limits — a mechanical
reason, not a new concept, the same trigger ADR-023/ADR-037 already
used for their own splits.

`build_agent_registry` moved here from `composition.py` on 2026-10-05
(ADR-055): that file reached its 800-line hard limit with the embedding
worker's one added input, and the registry belongs beside the agent/chat
wiring that consumes it. A move, not a behavior change.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kang.adapters.anthropic.provider import AnthropicProvider
from kang.adapters.config.agent_definitions_loader import discover_agent_definitions
from kang.adapters.config.providers_loader import ProvidersLoadError, load_providers
from kang.adapters.ollama.provider import OllamaProvider
from kang.adapters.os_windows.credentials import KeyringCredentialStore
from kang.adapters.sqlite.connection_pool import (
    RunOnWriter,
    bind_to_writer,
    run_inline,
)
from kang.adapters.sqlite.model_call_store import SqliteModelCallStore
from kang.agents.runtime.executor import (
    ChatTurnDeps,
    CognitiveExecutorDeps,
    run_chat_turn,
)
from kang.domain.ports.conversation_store import ConversationStore
from kang.domain.ports.invocation import InvocationStore
from kang.domain.ports.provider_config import ProvidersConfig
from kang.kernel.context.assembler import AssemblyRequest, ContextAssembler
from kang.kernel.orchestrator.registry import AgentRegistry, build_checked_registry
from kang.kernel.router.router import Router

__all__ = [
    "ChatRun",
    "ChatWiringDeps",
    "build_agent_registry",
    "build_router",
    "make_chat_run",
]

# (message, context_chips, conversation_id) -> {"reply": str,
# "degraded": bool, "conversation_id": str}, verbatim — mirrors
# `api/operations/chat_ops.py`'s own ChatRun alias exactly (that module
# may not import this one, api -> agents/kernel both being forbidden —
# 17 §4.3.8); the composition root is the one place both shapes are
# known to agree. May raise ConversationNotFound (domain.ports) for an
# unknown client-supplied conversation_id — chat_ops.py's own handler
# catches it.
ChatRun = Callable[[str, list[str], str | None, str], dict]


def build_router(
    kang_home: Path, kang, clock, run_on_writer: RunOnWriter = run_inline
) -> Router:
    """ADR-044: the first real wiring of the Model Router into a running
    `Core`. Fail-OPEN, not fail-closed — deliberately the opposite of
    `build_agent_registry`'s own posture (below):
    `providers.toml` is a live, hand-editable, `%KANG_HOME%`-scoped file
    (D003) Kang might genuinely edit or typo, and ADR-038 D5 already
    decided its OWN fail-closed shape for the Router's own routing
    decisions (an absent/invalid file yields the empty `ProvidersConfig`,
    routing everything to nothing) — reused verbatim here rather than
    bricking boot over it, the same `_load_grants`-style reasoning for a
    hand-edited config file. Constructing `KeyringCredentialStore`/
    `AnthropicProvider` never touches the network or the keychain itself
    (both read lazily, inside `.call()`) — safe to always build,
    credential or not."""
    try:
        config = load_providers(kang_home / "config" / "providers.toml")
    except ProvidersLoadError:
        config = ProvidersConfig()
    providers = {
        "anthropic": AnthropicProvider(KeyringCredentialStore()),
        # ADR-055 D2: embedding only; constructing it touches no network.
        "ollama": OllamaProvider(),
    }
    # ADR-063: the chat path calls the Router from the model lane.
    calls = bind_to_writer(SqliteModelCallStore(kang), run_on_writer)
    return Router(config, providers, calls, clock)


def build_agent_registry(definitions_dir: Path) -> AgentRegistry:
    """ADR-043: the first real wiring of AG-004's `AgentRegistry` into a
    running `Core`. Deliberately not caught — `agents/definitions/`
    ships inside the package, never hand-edited (unlike
    `permissions.toml`), so a bad definition here means the shipped
    code itself is broken; refusing to boot is the honest signal, not a
    degraded, dormant registry hiding a real defect (ADR-043 D1's own
    argument). Split out of `_build_core_locked` purely to keep that
    function under the size lint's line limit (11 §4), not a domain
    concept of its own; moved from `composition.py` (ADR-055)."""
    return build_checked_registry(discover_agent_definitions(definitions_dir))


@dataclass(frozen=True)
class ChatWiringDeps:
    """Everything `make_chat_run` needs (11 §4: beyond a few params, a
    dataclass — this crossed that line the moment ADR-046 added
    `conversations`)."""

    agent_definitions_dir: Path
    agent_registry: AgentRegistry
    router: Router
    conversations: ConversationStore
    sessions: object
    new_id: object
    clock: object
    # ADR-058 D7: the kernel Context Assembler and where its manifest lands.
    assembler: ContextAssembler
    invocations: InvocationStore
    # ADR-063: how this turn's stores are reached from the model lane.
    run_on_writer: RunOnWriter = run_inline


def make_chat_run(wiring: ChatWiringDeps) -> ChatRun:
    """Builds the plain `ChatRun` callable `chat_ops.make_chat_send_handler`
    needs (ADR-044/046) — `api` may not import `kang.agents`, so this
    closure, not the handler itself, is where `run_chat_turn` is
    actually called. Reads the real `chat` `AgentDefinition` from the
    registry on every call (never cached) — the same "always the
    current, validated definition" posture every other registry lookup
    in this codebase already has."""

    def read_prompt(agent) -> str:
        path = wiring.agent_definitions_dir / agent.id / agent.prompt_file
        return path.read_text(encoding="utf-8")

    deps = ChatTurnDeps(
        cognitive=CognitiveExecutorDeps(
            route=wiring.router.route,
            read_prompt=read_prompt,
            sessions=bind_to_writer(wiring.sessions, wiring.run_on_writer),
            new_id=wiring.new_id,
            clock=wiring.clock,
        ),
        conversations=bind_to_writer(wiring.conversations, wiring.run_on_writer),
    )

    def assembling(agent, correlation_id: str):
        if agent.recipe is None:
            return None

        def on_writer(message: str) -> str:
            assembly = wiring.assembler.assemble(
                AssemblyRequest(agent.id, agent.recipe, message, correlation_id)
            )
            wiring.invocations.attach_manifest(correlation_id, assembly.manifest)
            return assembly.context

        return lambda message: wiring.run_on_writer(lambda: on_writer(message))

    def chat_run(
        message: str,
        context_chips: list[str],
        conversation_id: str | None,
        correlation_id: str,
    ) -> dict:
        agent = wiring.agent_registry.get("chat")
        if agent is None:
            raise KeyError(
                "chat.send was registered but no 'chat' agent exists in "
                "the AgentRegistry — a wiring defect, not a runtime "
                "condition to degrade past"
            )
        return run_chat_turn(
            agent,
            message,
            context_chips,
            conversation_id,
            deps,
            assembling(agent, correlation_id),
        )

    return chat_run
