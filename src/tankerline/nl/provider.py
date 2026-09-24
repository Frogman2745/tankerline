"""The LLM provider interface.

Everything the language model does in Tankerline goes through this protocol. Two things
follow from that, and both are deliberate.

First, the provider is swappable. Nothing above this layer imports the Anthropic SDK, so
the parser can run against a different vendor, a local model, or the deterministic
offline provider used in tests.

Second, and more importantly, **the provider returns proposals, never decisions**. Its
entire vocabulary is ``ConstraintProposal`` -- a request to constrain the allocator. There
is no shape in this module that can express an assignment, so no prompt, jailbreak or
model error can produce one. The LLM cannot allocate aircraft because it has no way to say
so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """The provider could not be reached or returned something unusable."""


class ProviderUnavailableError(ProviderError):
    """The provider is not configured -- typically a missing API key."""


@dataclass(frozen=True, slots=True)
class ConstraintProposal:
    """One constraint the model proposes, before any validation.

    Fields are deliberately loose strings. The model is allowed to be wrong here; being
    wrong in a *typed* way is what lets the grounding layer reject it precisely instead of
    guessing what was meant.
    """

    kind: str
    strength: str = "HARD"
    aircraft_ref: str | None = None
    incident_ref: str | None = None
    count: int | None = None
    #: The span of the dispatcher's own words this came from, for audit.
    source_text: str = ""
    #: The model's own account of why. Never used for control flow.
    rationale: str = ""


@dataclass(frozen=True, slots=True)
class Usage:
    """Token counts, for the cost numbers Phase 4 reports."""

    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
        )


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    """What a provider returns for one utterance."""

    proposals: tuple[ConstraintProposal, ...] = ()
    #: Spans the provider could not interpret. Saying so is a correct answer; guessing is
    #: not, and an utterance nobody can parse must never become a silent no-op.
    unparsed: tuple[str, ...] = ()
    #: Set when the provider declined the whole utterance, with the reason.
    refusal: str | None = None

    model: str = ""
    latency_ms: float = 0.0
    usage: Usage = field(default_factory=Usage)
    raw: str = ""

    @property
    def is_refusal(self) -> bool:
        return self.refusal is not None


@runtime_checkable
class LLMProvider(Protocol):
    """Turns dispatcher prose into constraint proposals.

    Implementations must not raise on an unparseable utterance. Returning an empty
    ``proposals`` with populated ``unparsed`` is the correct response to prose the model
    does not understand -- the parser turns that into a visible gap rather than silence.
    """

    name: str
    model: str

    def propose_constraints(
        self,
        utterance: str,
        *,
        aircraft_catalog: tuple[tuple[str, str], ...],
        incident_catalog: tuple[tuple[str, str], ...],
    ) -> ProviderResponse:
        """Propose constraints for ``utterance``.

        ``aircraft_catalog`` and ``incident_catalog`` are ``(id, human_label)`` pairs. They
        are passed rather than inferred so the model has an explicit, closed vocabulary of
        identifiers to choose from, and so anything outside it is detectably invented.
        """
        ...

    def is_available(self) -> bool:
        """Whether this provider can currently be called."""
        ...
