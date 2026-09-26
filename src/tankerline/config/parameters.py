"""Typed access to ops_parameters.yaml.

Every operational limit enters the system through this module. Nothing reads the YAML
directly, and no operational figure is written as a literal anywhere else.

Parameter leaves are ``{value, source, ...}`` rather than bare numbers, so a value can
never be separated from the question of where it came from. ``iter_leaves`` exists so a
test can assert that separation never happens.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from tankerline.domain.enums import (
    AircraftCategory,
    DeliverySystem,
    SupervisionRole,
    WingType,
)
from tankerline.paths import config_dir

DEFAULT_PARAMETERS_PATH = config_dir() / "ops_parameters.yaml"

#: Source ids that mark a value as a placeholder rather than a sourced fact.
ASSUMPTION_SOURCES = frozenset({"MODEL_ASSUMPTION", "SYNTHETIC_SCENARIO"})


#: When not ``None``, every successful parameter read records its dotted path here.
#:
#: WHY THIS EXISTS. The sensitivity sweep ranked `cycle.default_cruise_speed_knots` for
#: every delivery category at 0% for a run, and that 0% was not a measurement -- nothing
#: read the parameter at all. A value with no consumer and a value with no influence
#: produce identical output from a sweep, and only one of them is a finding about the
#: model. Recording reads is the difference: a parameter nobody asked for cannot hide
#: behind a plausible-looking zero.
_READ_LOG: set[str] | None = None


@contextmanager
def record_parameter_reads() -> Iterator[set[str]]:
    """Collect every parameter path read inside the block.

    Not thread-safe and not meant to be: it exists for tests and audits, where a single
    run is the whole point.
    """
    global _READ_LOG
    previous, _READ_LOG = _READ_LOG, set()
    try:
        yield _READ_LOG
    finally:
        seen, _READ_LOG = _READ_LOG, previous
        if previous is not None:
            previous |= seen


class MissingParameterError(KeyError):
    """Raised when code asks for a parameter the configuration does not define.

    Deliberately fatal. Defaulting a missing operational limit to zero, infinity or a
    plausible-looking number is how an unsourced figure gets into a plan.
    """


@dataclass(frozen=True, slots=True)
class Parameter:
    """One configured value together with where it came from."""

    path: str
    value: Any
    source: str
    note: str = ""
    citation_page: str = ""
    todo_sme: bool = False

    @property
    def is_assumption(self) -> bool:
        return self.source in ASSUMPTION_SOURCES

    @property
    def is_placeholder(self) -> bool:
        """True for values the SME still has to supply.

        Driven by the explicit ``todo_sme`` field rather than by a YAML comment. Comments
        are discarded by the parser, so a comment-only marker would leave most placeholders
        invisible to the inventory that exists to surface them.
        """
        return self.todo_sme or "TODO(SME)" in self.note


class OpsParameters:
    """All operational limits, addressed by dotted path."""

    def __init__(self, raw: dict[str, Any], *, path: Path | None = None) -> None:
        self._raw = raw
        self._path = path
        self.meta: dict[str, Any] = raw.get("meta", {})
        self._parameters: dict[str, Any] = raw.get("parameters", {})

    @classmethod
    def load(cls, path: Path | None = None) -> OpsParameters:
        target = path or DEFAULT_PARAMETERS_PATH
        return cls(yaml.safe_load(target.read_text(encoding="utf-8")), path=target)

    # ------------------------------------------------------------------ raw access

    def node(self, dotted: str) -> Any:
        current: Any = self._parameters
        for part in dotted.split("."):
            if not isinstance(current, dict) or part not in current:
                raise MissingParameterError(
                    f"ops_parameters.yaml defines no {dotted!r}. Add it rather than "
                    "defaulting -- an operational limit with no configured value and no "
                    "source is exactly what this file exists to prevent."
                )
            current = current[part]
        return current

    def parameter(self, dotted: str) -> Parameter:
        node = self.node(dotted)
        if not isinstance(node, dict) or "value" not in node:
            raise MissingParameterError(f"{dotted!r} is a group, not a parameter")
        if _READ_LOG is not None:
            _READ_LOG.add(dotted)
        return Parameter(
            path=dotted,
            value=node["value"],
            source=node.get("source", ""),
            note=node.get("note", ""),
            citation_page=node.get("citation_page", ""),
            todo_sme=bool(node.get("todo_sme", False)),
        )

    def value(self, dotted: str) -> Any:
        return self.parameter(dotted).value

    def by_category(self, dotted: str, category: AircraftCategory) -> Any:
        return self.parameter(f"{dotted}.{category.value}").value

    def by_role(self, dotted: str, role: SupervisionRole) -> Any:
        return self.parameter(f"{dotted}.{role.value}").value

    # ------------------------------------------------ supervision fuel budget (SME spec)
    #
    # THREE ROLE-KEYED ACCESSORS USED TO LIVE HERE and are deliberately gone, along with
    # the vocabulary of the model they served -- which is why none of its identifiers appear
    # anywhere in src/ any more, including in comments. A reader grepping for the old model
    # should find nothing; the history is in docs/GAP_ANALYSIS.md and the commit that made
    # the change. tests/test_supervision_reach.py enforces that.
    #
    # The short version: endurance belongs to the AIRFRAME, not to the role a crew fills,
    # and the second leg of a sortie is to a compatible fueling location rather than back
    # where it started. The SME specification replaced the old formulation outright.

    def supervision_gross_endurance_minutes(self, platform: str) -> int:
        """Gross endurance BEFORE reserve, for one named platform.

        Gross is the whole point of the name: the fuel-budget calculation subtracts the
        reserve exactly once, and a figure that had already had reserve taken out would be
        double-counted with no symptom other than plans that are quietly too conservative.
        """
        return int(
            self.value(
                f"supervision.fuel_budget.aircraft_endurance.{platform}"
                ".gross_endurance_minutes_before_reserve"
            )
        )

    def supervision_platform_for_role(self, role: SupervisionRole) -> str:
        """Which platform's endurance a role inherits when its record names none.

        Every one of these is a temporary category default and says so in its own
        verification_status. A Lead Plane is not an OV-10; it borrows the conservative
        OV-10 figure until somebody supplies its own.
        """
        return str(
            self.value(
                f"supervision.fuel_budget.temporary_category_defaults.{role.value}.inherit_from"
            )
        )

    def supervision_endurance_verification_status(self, role: SupervisionRole) -> str:
        """The verification status that travels with an inherited endurance figure.

        Exposed rather than left in the YAML so a reach decision can say which of its
        inputs is unverified. An ASM reads UNVERIFIED_UNLESS_PLATFORM_IS_OV10, which is
        exactly true: name an OV-10 on the record and the figure becomes the verified one.
        """
        path = f"supervision.fuel_budget.temporary_category_defaults.{role.value}.inherit_from"
        # Read the leaf through `value` first so the access is recorded and validated, then
        # take the extra key off the node. tests/test_parameter_consumers.py audits reads,
        # and a status fetched behind the recorder's back would look like dead config.
        self.value(path)
        return str(self.node(path).get("verification_status", "UNKNOWN"))

    def supervision_fuel_reserve_minutes(self, *, night: bool, wing: WingType) -> int:
        """Fuel that must remain on landing, and it is NOT one number.

        14 CFR 91.151 splits three ways and the model has to as well:

            (a)(1) airplane, day    30 min
            (a)(2) airplane, night  45 min
            (b)    rotorcraft       20 min, with NO night increase

        The night floor applies to FIXED WING only. "Night means 45" would be wrong for a
        helicopter coordinator, and the reserve this replaced was 45 for every airplane
        role -- meeting the night figure by coincidence rather than by rule, so correcting
        the day value to its true 30 would have silently breached the night floor with
        nothing to catch it. Hence the explicit floor and the test that guards it.

        Part 91 is a sanity floor here and not the governing authority: CAL FIRE flies
        public aircraft operations under agency policy, which typically exceeds it.
        """
        reserve = int(self.value("supervision.fuel_budget.fuel_reserve_minutes"))
        if night and wing is WingType.FIXED_WING:
            return max(
                reserve, int(self.value("supervision.fuel_budget.night_reserve_floor_minutes"))
            )
        return reserve

    @property
    def supervision_minimum_useful_on_scene_minutes(self) -> int:
        """Below this the supervisor arrives without supervising."""
        return int(self.value("supervision.fuel_budget.minimum_useful_on_scene_minutes"))

    @property
    def night_ops_max_flight_time_minutes(self) -> int:
        """CA_CISRM_2026 p.97: night operations typically within one hour of the host base."""
        return int(self.value("night_operations.max_flight_time_from_host_base_minutes"))

    def home_base_recovery_preferred(self, category: AircraftCategory) -> bool:
        """Whether this category recovers to its home base by preference.

        Per category because the SME's answer differs by type: SEATs take the nearest
        compatible base, everything else prefers home unless something prevents it.
        """
        return bool(self.by_category("recovery.home_base_preferred.by_category", category))

    @property
    def max_home_base_detour_nm(self) -> float:
        """How much further than the nearest base a home-base recovery may be."""
        return float(self.value("recovery.max_home_base_detour_nm"))

    def by_delivery_system(self, dotted: str, system: DeliverySystem) -> Any:
        return self.parameter(f"{dotted}.{system.value}").value

    # ------------------------------------------------------- named accessors

    def mobilization_minutes(self, category: AircraftCategory) -> float:
        return float(self.by_category("planning.mobilization_time_minutes.by_category", category))

    def turnaround_minutes(self, category: AircraftCategory) -> float:
        return float(self.by_category("cycle.turnaround_time_minutes.by_category", category))

    def reload_minutes(self, aircraft, site) -> float:
        """Minutes to reload this aircraft at this base, most specific source first.

        1. the base's own table for this category
        2. the category default
        3. the delivery-system fallback

        Three layers rather than one because reload time depends on both the airframe and
        the ramp, and the sensitivity sweep ranks the airtanker figure in the top five --
        which makes averaging it across bases an expensive simplification.
        """
        category = aircraft.aircraft_category
        if site is not None and category in site.reload_service_minutes:
            return float(site.reload_service_minutes[category])
        try:
            return float(self.by_category("cycle.service_time_minutes.by_category", category))
        except MissingParameterError:
            return self.service_minutes(aircraft.delivery_system)

    def service_minutes(self, system: DeliverySystem) -> float:
        return float(
            self.by_delivery_system("cycle.service_time_minutes.by_delivery_system", system)
        )

    def synthetic_cruise_knots(self, category: AircraftCategory) -> float:
        """The fabricated cruise speed the synthetic generator gives this category.

        NOT a fallback. Nothing in the solver, capacity or validation path may call this:
        both engines refuse a record with no cruise speed rather than substituting an
        average. tests/test_supervision_reach.py asserts that the only caller is the
        generator, because the name a value carries stops mattering the moment production
        code reaches for it.
        """
        return float(
            self.by_category("synthetic_aircraft.cruise_speed_knots.by_category", category)
        )

    def max_response_radius_nm(self, category: AircraftCategory) -> float:
        return float(self.by_category("cycle.max_response_radius_nm.by_category", category))

    def max_wind_knots(self, category: AircraftCategory) -> float:
        return float(self.by_category("wind.max_sustained_wind_knots.by_category", category))

    @property
    def default_evaluation_window_minutes(self) -> int:
        return int(self.value("planning.default_evaluation_window_minutes"))

    @property
    def minimum_remaining_duty_minutes(self) -> int:
        return int(self.value("duty.minimum_remaining_duty_minutes"))

    @property
    def low_light_band_minutes(self) -> int:
        return int(self.value("light.low_light_band_minutes"))

    @property
    def seat_sunset_grace_minutes(self) -> int:
        return int(self.value("light.seat_on_ground_by_sunset_plus_minutes"))

    @property
    def allow_computed_light_fallback(self) -> bool:
        return bool(self.value("light.allow_computed_fallback"))

    @property
    def ics_capacity_bands(self) -> dict[str, dict[str, Any]]:
        return dict(self.node("airtanker.ics_type_capacity_bands_gallons")["bands"])

    @property
    def earth_radius_nm(self) -> float:
        return float(self.value("geometry.earth_radius_nm"))

    def route_factor(self, wing: WingType) -> float:
        """Great-circle to flown-track multiplier, per wing type.

        No default. A caller that does not know the wing is asking a geometric question
        ("which base is nearest") rather than a routing one, and should pass wing=None to
        `distance_nm` instead of guessing a multiplier.
        """
        return float(self.value(f"geometry.route_factor.by_wing.{wing.value}"))

    @property
    def default_max_incidents_per_supervisor(self) -> int:
        return int(self.value("supervision.default_max_incidents_per_supervisor"))

    @property
    def prefer_explicit_value_at_risk(self) -> bool:
        return bool(self.value("value_at_risk.prefer_explicit_score"))

    def value_at_risk_weight(self, name: str) -> float:
        return float(self.value(f"value_at_risk.weights.{name}"))

    def objective_weight(self, name: str) -> int:
        return int(self.value(f"objective.weights.{name}"))

    @property
    def solver_max_time_seconds(self) -> float:
        return float(self.value("solver.max_time_seconds"))

    @property
    def solver_num_workers(self) -> int:
        return int(self.value("solver.num_workers"))

    @property
    def solver_random_seed(self) -> int:
        return int(self.value("solver.random_seed"))

    # ------------------------------------------------------------------ inspection

    def iter_leaves(self) -> Iterator[Parameter]:
        """Yield every configured parameter, however deeply nested."""
        yield from _walk(self._parameters, prefix="")

    def placeholders(self) -> tuple[Parameter, ...]:
        """Every value still awaiting the subject-matter expert."""
        return tuple(p for p in self.iter_leaves() if p.is_placeholder)

    def unsourced(self) -> tuple[Parameter, ...]:
        """Every value carrying no source at all. Should always be empty."""
        return tuple(p for p in self.iter_leaves() if not p.source)


def _walk(node: Any, prefix: str) -> Iterator[Parameter]:
    if not isinstance(node, dict):
        return
    if "value" in node:
        yield Parameter(
            path=prefix,
            value=node["value"],
            source=node.get("source", ""),
            note=node.get("note", ""),
            citation_page=node.get("citation_page", ""),
            todo_sme=bool(node.get("todo_sme", False)),
        )
        return
    for key, child in node.items():
        child_prefix = f"{prefix}.{key}" if prefix else str(key)
        yield from _walk(child, child_prefix)
