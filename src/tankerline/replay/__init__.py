"""Expert replay evaluation: scenarios an expert has judged, scored against the system.

Phase 4. See ``case.py`` for why a case is a set of judgments rather than an expected
plan, and ``score.py`` for why engineer-authored and SME-authored judgments are never
added together.
"""

from tankerline.replay.case import (
    Authorship,
    Judgment,
    JudgmentKind,
    ReplayCase,
    ScenarioRef,
    load_cases,
)
from tankerline.replay.report import format_report
from tankerline.replay.score import Outcome, ReplayReport, run_replay, score_judgment

__all__ = [
    "Authorship",
    "Judgment",
    "JudgmentKind",
    "Outcome",
    "ReplayCase",
    "ReplayReport",
    "ScenarioRef",
    "format_report",
    "load_cases",
    "run_replay",
    "score_judgment",
]
