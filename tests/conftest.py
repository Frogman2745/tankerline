"""Shared fixtures.

Configuration is loaded once per session: it is read-only, and reloading it for every one
of a hundred scenarios would dominate the runtime of the suite.
"""

from __future__ import annotations

import pytest

from tankerline.config.parameters import OpsParameters
from tankerline.config.rules import RuleSet
from tankerline.domain.provenance import SourceCatalog


@pytest.fixture(scope="session")
def params() -> OpsParameters:
    return OpsParameters.load()


@pytest.fixture(scope="session")
def ruleset() -> RuleSet:
    return RuleSet.load()


@pytest.fixture(scope="session")
def catalog() -> SourceCatalog:
    return SourceCatalog.load()
