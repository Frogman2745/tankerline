"""Dispatcher prose in, validated constraints out.

The LLM's output crosses into Tankerline here and nowhere else. Every proposal is checked
against the scenario before it becomes a ``DispatcherConstraint``, and anything that fails
is **rejected with a reason** rather than dropped. A silently discarded constraint is worse
than a refused one: the dispatcher believes their instruction was understood.

What this module will not do:

* It will not guess an ambiguous reference.
* It will not repair a malformed proposal into a plausible one.
* It cannot emit an assignment, because ``ConstraintKind`` has no value that expresses one.

The last point is structural rather than enforced. There is no prompt that makes the
parser allocate an aircraft, because the type it returns cannot represent an allocation.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from tankerline.domain.constraint import (
    ConstraintKind,
    ConstraintStrength,
    DispatcherConstraint,
)
from tankerline.domain.scenario import Scenario
from tankerline.nl.grounding import Resolution, ResolutionMethod, ScenarioVocabulary
from tankerline.nl.provider import (
    ConstraintProposal,
    LLMProvider,
    ProviderResponse,
    ProviderUnavailableError,
    Usage,
)

#: Default penalty for a soft constraint the dispatcher did not weight.
#:
#: TODO(SME): verify. A soft constraint's weight is a policy judgement about how much a
#: preference is worth against delivered capacity.
DEFAULT_SOFT_PENALTY = 50_000

#: Kinds requiring a count operand.
NEEDS_COUNT = {
    ConstraintKind.MINIMUM_AIRCRAFT_ON_INCIDENT,
    ConstraintKind.MAXIMUM_AIRCRAFT_ON_INCIDENT,
}


@dataclass(frozen=True, slots=True)
class Rejection:
    """A proposal that did not survive validation, and why.

    Rejections are part of the output, not an error path. The dispatcher needs to see that
    something they said was not understood.
    """

    proposal: ConstraintProposal
    reason: str
    detail: str = ""

    def __str__(self) -> str:
        return f"[{self.reason}] {self.proposal.source_text or self.proposal.kind}: {self.detail}"


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Everything one utterance produced."""

    utterance: str
    constraints: tuple[DispatcherConstraint, ...] = ()
    rejections: tuple[Rejection, ...] = ()
    unparsed: tuple[str, ...] = ()
    refusal: str | None = None

    resolutions: tuple[Resolution, ...] = ()
    provider: str = ""
    model: str = ""
    latency_ms: float = 0.0
    usage: Usage = field(default_factory=Usage)

    @property
    def understood_everything(self) -> bool:
        return not self.rejections and not self.unparsed and self.refusal is None

    @property
    def is_empty(self) -> bool:
        return not self.constraints

    def summary(self) -> str:
        parts = [f"{len(self.constraints)} constraint(s)"]
        if self.rejections:
            parts.append(f"{len(self.rejections)} rejected")
        if self.unparsed:
            parts.append(f"{len(self.unparsed)} unparsed")
        if self.refusal:
            parts.append("refused")
        return ", ".join(parts)


class ConstraintParser:
    """Parses dispatcher prose into validated, grounded constraints."""

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def parse(self, utterance: str, scenario: Scenario) -> ParseResult:
        """Parse one utterance against one scenario."""
        vocabulary = ScenarioVocabulary(scenario)
        started = time.perf_counter()

        if not self.provider.is_available():
            raise ProviderUnavailableError(
                f"provider {self.provider.name!r} is not configured. Set its credentials, "
                "or use the offline pattern provider for tests."
            )

        response = self.provider.propose_constraints(
            utterance,
            aircraft_catalog=vocabulary.aircraft_catalog(),
            incident_catalog=vocabulary.incident_catalog(),
        )
        elapsed = (time.perf_counter() - started) * 1000.0

        if response.is_refusal:
            return ParseResult(
                utterance=utterance,
                refusal=response.refusal,
                unparsed=response.unparsed,
                provider=self.provider.name,
                model=response.model or self.provider.model,
                latency_ms=response.latency_ms or elapsed,
                usage=response.usage,
            )

        constraints: list[DispatcherConstraint] = []
        rejections: list[Rejection] = []
        resolutions: list[Resolution] = []

        for index, proposal in enumerate(response.proposals):
            outcome = self._validate(proposal, vocabulary, index, utterance)
            if isinstance(outcome, Rejection):
                rejections.append(outcome)
            else:
                constraint, used = outcome
                constraints.append(constraint)
                resolutions.extend(used)

        return ParseResult(
            utterance=utterance,
            constraints=tuple(constraints),
            rejections=tuple(rejections),
            unparsed=response.unparsed,
            resolutions=tuple(resolutions),
            provider=self.provider.name,
            model=response.model or self.provider.model,
            latency_ms=response.latency_ms or elapsed,
            usage=response.usage,
        )

    # ------------------------------------------------------------------ validation

    def _validate(
        self,
        proposal: ConstraintProposal,
        vocabulary: ScenarioVocabulary,
        index: int,
        utterance: str,
    ) -> tuple[DispatcherConstraint, list[Resolution]] | Rejection:
        try:
            kind = ConstraintKind(proposal.kind)
        except ValueError:
            return Rejection(
                proposal,
                "UNKNOWN_KIND",
                f"{proposal.kind!r} is not a constraint kind Tankerline accepts. The "
                f"closed set is {sorted(k.value for k in ConstraintKind)}.",
            )

        try:
            strength = ConstraintStrength(proposal.strength)
        except ValueError:
            return Rejection(
                proposal,
                "UNKNOWN_STRENGTH",
                f"{proposal.strength!r} is neither HARD nor SOFT.",
            )

        used: list[Resolution] = []

        aircraft_resolution = vocabulary.resolve_aircraft(proposal.aircraft_ref)
        if aircraft_resolution is not None:
            if not aircraft_resolution.ok:
                return Rejection(
                    proposal,
                    (
                        "AMBIGUOUS_AIRCRAFT"
                        if aircraft_resolution.method is ResolutionMethod.AMBIGUOUS
                        else "UNKNOWN_AIRCRAFT"
                    ),
                    aircraft_resolution.describe(),
                )
            used.append(aircraft_resolution)

        incident_resolution = vocabulary.resolve_incident(proposal.incident_ref)
        if incident_resolution is not None:
            if not incident_resolution.ok:
                return Rejection(
                    proposal,
                    (
                        "AMBIGUOUS_INCIDENT"
                        if incident_resolution.method is ResolutionMethod.AMBIGUOUS
                        else "UNKNOWN_INCIDENT"
                    ),
                    incident_resolution.describe(),
                )
            used.append(incident_resolution)

        if kind in NEEDS_COUNT and proposal.count is None:
            return Rejection(
                proposal,
                "MISSING_COUNT",
                f"{kind.value} needs a number of aircraft and none was given. Tankerline "
                "will not choose one on the dispatcher's behalf.",
            )

        try:
            constraint = DispatcherConstraint(
                constraint_id=f"NL-{index:03d}",
                kind=kind,
                strength=strength,
                aircraft_id=aircraft_resolution.resolved_id if aircraft_resolution else None,
                incident_id=incident_resolution.resolved_id if incident_resolution else None,
                count=proposal.count,
                penalty=(DEFAULT_SOFT_PENALTY if strength is ConstraintStrength.SOFT else 0),
                origin_text=proposal.source_text or utterance,
                rationale=proposal.rationale or None,
                source_ids=("USER_PROVIDED",),
            )
        except ValueError as error:
            # The domain model's own validators are the last gate. A proposal that gets
            # this far and still fails is malformed in a way the grounding checks do not
            # cover, and it stops here rather than being patched into something valid.
            return Rejection(proposal, "INVALID_CONSTRAINT", str(error))

        return constraint, used


def apply_to_scenario(scenario: Scenario, result: ParseResult) -> Scenario:
    """Attach parsed constraints to a scenario.

    Only the constraints that survived validation are attached. Rejections stay on the
    ``ParseResult`` for the dispatcher to review; they never silently become scenario
    state.
    """
    return scenario.model_copy(
        update={"dispatcher_constraints": scenario.dispatcher_constraints + result.constraints}
    )


def parse_all(
    parser: ConstraintParser,
    utterances: tuple[str, ...],
    scenario: Scenario,
) -> tuple[ParseResult, ...]:
    return tuple(parser.parse(utterance, scenario) for utterance in utterances)


__all__ = [
    "ConstraintParser",
    "ParseResult",
    "Rejection",
    "ProviderResponse",
    "apply_to_scenario",
    "parse_all",
]
