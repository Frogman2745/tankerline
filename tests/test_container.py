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


def _dockerignore_patterns() -> list[str]:
    return [
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def _excluded_by(path: str, patterns: list[str]) -> list[str]:
    import fnmatch

    return [p for p in patterns if fnmatch.fnmatch(path, p) or path.startswith(p.rstrip("/") + "/")]


def test_the_dockerignore_keeps_what_the_service_reads(dockerfile: str) -> None:
    """Excluding a config file would produce an image that starts and then cannot plan."""
    patterns = _dockerignore_patterns()
    required = (
        "config/ops_parameters.yaml",
        "config/supervision_rules.yaml",
        "data/sources/catalog.yaml",
        "data/sites/cisrm_bases.yaml",
        "data/sites/faa_coordinates.json",
        "evals/data/expert_replays.jsonl",
    )
    for path in required:
        excluded = _excluded_by(path, patterns)
        assert not excluded, f"{path} is excluded from the image by {excluded}"


def test_the_dockerignore_keeps_every_directory_the_dockerfile_copies(dockerfile: str) -> None:
    """A COPY of a path the build context excludes does not warn. It fails the build.

    THE HARDCODED LIST ABOVE IS WHY THIS EXISTS. It names five files, it has named them
    since before /api/replay was written, and it therefore said nothing when evals/ --
    excluded from the context back when nothing in the image read it -- stayed excluded
    after the Dockerfile started copying it. The build died with `"/evals": not found`,
    which is at least loud; the same omission in the opposite order is the silent 500
    this endpoint already shipped once.

    Deriving the list from the Dockerfile means the two files cannot disagree about what
    the image contains, whichever one is edited first.
    """
    runtime_stage = dockerfile.split("\nFROM ")[-1]
    copied = re.findall(r"^COPY ([a-z]+) \./", runtime_stage, re.M)
    assert copied, "no COPY lines found in the runtime stage; this test would be vacuous"

    patterns = _dockerignore_patterns()
    for directory in copied:
        excluded = _excluded_by(directory + "/", patterns)
        assert not excluded, (
            f"the Dockerfile copies {directory}/ and .dockerignore excludes it via "
            f'{excluded}; the build will fail with "/{directory}": not found'
        )


def test_the_image_copies_every_directory_the_runtime_reads(dockerfile: str) -> None:
    """Scan the source for resource-root-relative directories; the image must copy each.

    THE GENERAL FORM OF A REAL OUTAGE. evals/data/expert_replays.jsonl sits outside the
    wheel on purpose -- it is reviewed data, and data that needs a rebuild to change is
    data nobody edits -- so the image has to copy it explicitly. It did not, and
    /api/replay answered 500 to every request on the deployed service while the whole
    test suite passed, because the suite runs in a checkout where the file is simply
    there.

    Asserting `COPY evals` specifically would fix one file and leave the next one
    exposed. This reads the source instead: anything resolved against the resource root,
    or named in a `Path("<dir>") / ...` constant, has to appear in the runtime stage's
    COPY lines. A new data directory that nobody adds to the Dockerfile fails here
    rather than in production.
    """
    referenced: set[str] = set()
    for module in (REPO / "src" / "tankerline").rglob("*.py"):
        source = module.read_text(encoding="utf-8")
        referenced |= set(re.findall(r'resource_root\(\)\s*/\s*"([a-z_]+)"', source))
        referenced |= set(re.findall(r'Path\("([a-z_]+)"\)\s*/', source))

    assert referenced, "found no resource directories; this scan would pass vacuously"

    # Only the final stage. The build stage copies src/ to build the wheel, and that
    # directory is deliberately absent from the runtime image.
    runtime_stage = dockerfile.split("\nFROM ")[-1]
    copied = set(re.findall(r"^COPY ([a-z]+) \./", runtime_stage, re.M))

    missing = referenced - copied
    assert not missing, (
        f"the runtime reads {sorted(missing)} and the image does not copy "
        f"it; the image copies {sorted(copied)}"
    )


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
    """EXPOSE, the default in CMD, and compose must all name the same port.

    THE CMD IS NO LONGER A LITERAL and this test had to learn why. Cloud Run, Render and
    most container hosts inject $PORT and expect the process to bind it; binding a hardcoded
    port means the platform's health check never connects and the deploy fails with nothing
    useful in the log. So the command is `--port ${PORT:-8010}`.

    That makes the contract two things rather than one: the DEFAULT must still agree with
    EXPOSE and with compose, which is what keeps `docker run -p 8010:8010` and the CI
    container job working; and the command must still be overridable, or the whole point of
    the change is lost. Both are asserted.
    """
    exposed = re.search(r"^EXPOSE (\d+)", dockerfile, re.MULTILINE)
    assert exposed, "the Dockerfile no longer declares a port"
    port = exposed.group(1)

    default = re.search(r"--port \$\{PORT:-(\d+)\}", dockerfile)
    assert default, (
        "the command no longer takes its port from $PORT with a default; a hardcoded port "
        "cannot be deployed to a host that injects one"
    )
    assert default.group(1) == port, (
        f"EXPOSE says {port} and the command defaults to {default.group(1)}; "
        "docker run -p and the CI container job both assume they agree"
    )
    assert port in COMPOSE.read_text(encoding="utf-8")


def test_the_healthcheck_follows_the_port_the_service_is_actually_on(dockerfile: str) -> None:
    """A healthcheck pinned to 8010 reports unhealthy forever on a host that injects $PORT.

    Worse than a failed deploy, because the container is serving perfectly well and the
    platform kills it anyway for failing a probe aimed at the wrong port.
    """
    healthcheck = dockerfile.split("HEALTHCHECK", 1)[1].split("CMD [", 1)[0]
    assert "PORT" in healthcheck, (
        "the healthcheck does not read $PORT, so it probes a port the service may not be on"
    )
    assert "/api/health" in healthcheck, "the healthcheck no longer probes the health route"


def test_the_verification_script_is_present_and_documented() -> None:
    """The honest substitute for a build, and it should stay runnable."""
    script = REPO / "scripts" / "verify_container_contract.py"
    assert script.is_file()
    # The docstring wraps, so a phrase can straddle a newline. Compare on collapsed
    # whitespace rather than on the file's line breaks, which are a formatting detail.
    prose = " ".join(script.read_text(encoding="utf-8").split())
    assert "never been built" in prose, "the script no longer says the image is unbuilt"
    assert "NOT verified" in prose, "the script no longer says what it cannot check"


# ------------------------------------------------------------------ CI


WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def workflow() -> dict:
    import yaml

    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _all_run_steps(workflow: dict, job: str) -> str:
    return "\n".join(step.get("run", "") for step in workflow["jobs"][job]["steps"])


def test_ci_builds_and_runs_the_image(workflow: dict) -> None:
    """The verification script says what it cannot check. CI is where that happens."""
    steps = _all_run_steps(workflow, "container")
    assert "docker build" in steps
    assert "docker run" in steps


def test_ci_closes_the_gaps_the_local_script_names(workflow: dict) -> None:
    """Each gap in verify_container_contract.py's docstring needs a step that covers it.

    Without this, the script can go on promising that CI covers the base image and the
    non-root user long after somebody deleted the steps that did.
    """
    steps = _all_run_steps(workflow, "container")

    # the base image, and pip on python:3.12-slim
    assert "docker build" in steps
    # the non-root user, and that it can read what it needs
    assert "id -u" in steps and "10001" in steps
    # the runtime sandbox, with the same flags as docker-compose.yml
    for flag in ("--read-only", "no-new-privileges:true", "--cap-drop"):
        assert flag in steps, f"CI does not run the container with {flag}"
    # the healthcheck the Dockerfile defines, rather than a curl that bypasses it
    assert ".State.Health.Status" in steps


def test_ci_asserts_nothing_is_auto_approved(workflow: dict) -> None:
    """The architecture principle, checked against a running container.

    A plan served by the image must still come back pending human approval.
    """
    assert "PENDING_HUMAN_APPROVAL" in _all_run_steps(workflow, "container")


def test_ci_runs_the_tests_and_the_linter(workflow: dict) -> None:
    steps = _all_run_steps(workflow, "test")
    assert "pytest" in steps
    assert "ruff check" in steps
    assert "ruff format --check" in steps
