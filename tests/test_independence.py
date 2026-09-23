"""The validator's independence, enforced rather than asserted.

The headline Phase 0 claim is "zero hard-constraint violations, independently checked". That
claim is worth exactly as much as the independence is real. A validator that imported the
solver's capacity function could only ever confirm that the solver had applied its own
arithmetic consistently; it could never catch the arithmetic being wrong.

So the boundary is a failing test rather than a paragraph in a README. If someone adds
``from tankerline.capacity import ...`` to the validator to remove a little duplication,
this test tells them what they just gave up.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

VALIDATION_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "tankerline" / "validation"

#: Modules the validator must never import. Each would let the solver's own reasoning leak
#: into the thing that is supposed to be checking it.
FORBIDDEN_PREFIXES = (
    "tankerline.solver",
    "tankerline.capacity",
    "tankerline.routing",
    "tankerline.baseline",
    "tankerline.compare",
    "tankerline.run",
)

#: Modules the validator may import: the domain vocabulary, the configuration, and pure
#: arithmetic that carries no allocation policy.
ALLOWED_PREFIXES = (
    "tankerline.domain",
    "tankerline.config",
    "tankerline.geo",
    "tankerline.timeline",
    "tankerline.validation",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def _validation_modules() -> list[Path]:
    return sorted(p for p in VALIDATION_PACKAGE.rglob("*.py"))


def test_validation_package_is_not_empty() -> None:
    assert _validation_modules(), "no validator modules found; the boundary test is vacuous"


@pytest.mark.parametrize("module_path", _validation_modules(), ids=lambda p: p.name)
def test_validator_never_imports_solver_side_code(module_path: Path) -> None:
    """No module under tankerline.validation may import the implementation it checks."""
    offenders = sorted(
        imported
        for imported in _imported_modules(module_path)
        if imported.startswith(FORBIDDEN_PREFIXES)
    )
    assert not offenders, (
        f"{module_path.name} imports {offenders}. The validator must re-derive these "
        "independently -- sharing the implementation would make the zero-violations "
        "result meaningless, because both sides would be making the same mistake."
    )


@pytest.mark.parametrize("module_path", _validation_modules(), ids=lambda p: p.name)
def test_validator_imports_stay_inside_the_allowed_set(module_path: Path) -> None:
    """Catch new tankerline dependencies the allow-list has not considered."""
    unexpected = sorted(
        imported
        for imported in _imported_modules(module_path)
        if imported.startswith("tankerline") and not imported.startswith(ALLOWED_PREFIXES)
    )
    assert not unexpected, (
        f"{module_path.name} imports {unexpected}, which the independence allow-list does "
        "not cover. Either it belongs in ALLOWED_PREFIXES with a reason, or the validator "
        "should re-derive it."
    )
