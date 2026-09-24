"""The container definition, checked without a container runtime.

Docker was unavailable in the environment this was built in, so the image has never been
built or run. These tests do not pretend otherwise. They check the properties of the
Dockerfile and compose file that *can* be checked by reading them — the ones that are easy
to lose in an edit and expensive to discover in production.

`scripts/verify_container_contract.py` goes further: it builds the wheel, installs it into
a clean environment and exercises the service from a replica of the image's layout. That is
how the `__file__`-relative path bug was caught, one step short of a real build.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DOCKERFILE = REPO / "Dockerfile"
COMPOSE = REPO / "docker-compose.yml"
DOCKERIGNORE = REPO / ".dockerignore"


@pytest.fixture(scope="module")
def dockerfile() -> str:
    return DOCKERFILE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def compose() -> str:
    return COMPOSE.read_text(encoding="utf-8")


# ------------------------------------------------------------------ security posture


def test_the_service_does_not_run_as_root(dockerfile: str) -> None:
    """Nothing here needs privilege: the service reads configuration and computes."""
    assert re.search(r"^USER\s+tankerline", dockerfile, re.MULTILINE)
    # USER must come after the files are chowned, or the process cannot read them.
    assert dockerfile.index("chown") < dockerfile.index("USER tankerline")


def test_the_runtime_stage_carries_no_build_tooling(dockerfile: str) -> None:
    """A compiler in a runtime image is attack surface that does nothing."""
    runtime = dockerfile.split("AS runtime", 1)[1]
    assert "pip install --no-cache-dir build" not in runtime
    assert "python -m build" not in runtime


def test_the_build_is_multi_stage(dockerfile: str) -> None:
    assert "AS build" in dockerfile and "AS runtime" in dockerfile
    assert "COPY --from=build" in dockerfile


def test_the_compose_file_hardens_the_runtime(compose: str) -> None:
    for setting in ("read_only: true", "no-new-privileges:true", "cap_drop"):
        assert setting in compose, f"{setting} missing from docker-compose.yml"


def test_a_writable_tmp_is_provided(compose: str) -> None:
    """A read-only root filesystem still needs somewhere to write temporary files."""
    assert "tmpfs" in compose and "/tmp" in compose


# ------------------------------------------------------------------ correctness


def test_a_healthcheck_probes_the_health_endpoint(dockerfile: str) -> None:
    assert "HEALTHCHECK" in dockerfile
    assert "/api/health" in dockerfile


def test_configuration_is_copied_rather_than_packaged(dockerfile: str) -> None:
    """Changing an operational parameter must not require rebuilding the wheel.

    A limit buried inside a wheel is a limit nobody will edit, which defeats the point of
    externalising it.
    """
    assert re.search(r"^COPY config \./config", dockerfile, re.MULTILINE)
    assert re.search(r"^COPY data \./data", dockerfile, re.MULTILINE)


def test_the_workdir_is_where_config_lands(dockerfile: str) -> None:
    """paths.resource_root() falls back to the working directory; this is that contract."""
    assert re.search(r"^WORKDIR /app", dockerfile, re.MULTILINE)
    assert "COPY config ./config" in dockerfile


def test_the_api_extra_is_used_rather_than_restating_versions(dockerfile: str) -> None:
    """Two lists of version constraints drift. pyproject.toml is the single source."""
    assert "[api]" in dockerfile
    runtime = dockerfile.split("AS runtime", 1)[1]
    assert "fastapi>=" not in runtime, "fastapi version restated in the Dockerfile"
    assert "uvicorn[standard]>=" not in runtime


def test_every_file_the_dockerfile_copies_exists(dockerfile: str) -> None:
    """A COPY of a path that is not there fails the build at the worst moment."""
    for source in re.findall(r"^COPY (?!--from)([^\s]+)", dockerfile, re.MULTILINE):
        assert (REPO / source).exists(), f"Dockerfile copies {source!r}, which does not exist"


def test_the_dockerignore_keeps_what_the_service_reads(dockerfile: str) -> None:
    """Excluding a config file would produce an image that starts and then cannot plan."""
    import fnmatch

    patterns = [
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    required = (
        "config/ops_parameters.yaml",
        "config/supervision_rules.yaml",
        "data/sources/catalog.yaml",
        "data/sites/cisrm_bases.yaml",
        "data/sites/faa_coordinates.json",
    )
    for path in required:
        excluded = [
            p
            for p in patterns
            if fnmatch.fnmatch(path, p) or path.startswith(p.rstrip("/") + "/")
        ]
        assert not excluded, f"{path} is excluded from the image by {excluded}"


def test_the_sop_corpus_is_optional(dockerfile: str) -> None:
    """A missing corpus must degrade one endpoint, not prevent the service starting."""
    assert "FETCH_SOP" in dockerfile
    assert 'if [ "$FETCH_SOP" = "true" ]' in dockerfile


def test_the_image_states_it_is_not_for_operational_use(dockerfile: str) -> None:
    """Visible to anyone reading `docker inspect`."""
    assert "NOT FOR OPERATIONAL USE" in dockerfile
    assert "TANKERLINE_NOT_FOR_OPERATIONAL_USE" in dockerfile


def test_bytecode_writing_is_disabled(dockerfile: str) -> None:
    """The root filesystem is read-only at runtime; .pyc writes would fail noisily."""
    assert "PYTHONDONTWRITEBYTECODE=1" in dockerfile


def test_the_exposed_port_matches_the_command(dockerfile: str) -> None:
    exposed = re.search(r"^EXPOSE (\d+)", dockerfile, re.MULTILINE)
    assert exposed
    assert f'"--port", "{exposed.group(1)}"' in dockerfile
    assert exposed.group(1) in COMPOSE.read_text(encoding="utf-8")


def test_the_verification_script_is_present_and_documented() -> None:
    """The honest substitute for a build, and it should stay runnable."""
    script = REPO / "scripts" / "verify_container_contract.py"
    assert script.is_file()
    # The docstring wraps, so a phrase can straddle a newline. Compare on collapsed
    # whitespace rather than on the file's line breaks, which are a formatting detail.
    prose = " ".join(script.read_text(encoding="utf-8").split())
    assert "never been built" in prose, "the script no longer says the image is unbuilt"
    assert "NOT verified" in prose, "the script no longer says what it cannot check"
