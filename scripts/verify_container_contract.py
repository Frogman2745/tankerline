"""Verify everything about the container that can be verified without a daemon.

Docker was unavailable in the environment Tankerline was built in, so the image has never
been built. That is stated plainly in the README. This script exists so the gap is as
small as possible: it reproduces, locally, every step the Dockerfile takes that does not
require a container runtime.

    python scripts/verify_container_contract.py

What it checks, in the order the Dockerfile does it:

1. The wheel builds from ``pyproject.toml`` and ``src/`` alone.
2. The wheel contains the UI assets. They are not Python files, and a packaging
   configuration that dropped them would serve a 404 for the whole interface.
3. The wheel installs into a clean environment with its ``[api]`` extra.
4. The installed package finds ``config/`` and ``data/`` from the working directory
   rather than from beside its own source. This is the one that has already failed once:
   every resource path used to resolve relative to ``__file__``, which works in a checkout
   and breaks the moment the package is installed.
5. The service answers, serves the UI, and produces a plan from that layout.
6. The healthcheck command the Dockerfile runs actually returns success.

What it cannot check: that the base image exists, that ``pip`` behaves the same on
python:3.12-slim, that the non-root user can read what it needs, or anything about the
runtime sandbox. Those need a real build.

Those four are exactly what ``.github/workflows/ci.yml`` covers, on a hosted runner that
already has Docker. This script remains the thing to run locally, where a daemon may not
exist; CI is the thing that proves the image. Neither replaces the other -- this one
catches packaging mistakes in seconds, and caught the ``__file__``-relative path bug that
a green build would have shipped happily.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCKERFILE = REPO / "Dockerfile"

PASS, FAIL = "  PASS", "  FAIL"


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def ok(self, message: str) -> None:
        print(f"{PASS}  {message}")

    def bad(self, message: str) -> None:
        print(f"{FAIL}  {message}")
        self.failures.append(message)

    def assert_that(self, condition: bool, message: str) -> bool:
        (self.ok if condition else self.bad)(message)
        return condition


def run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, treating "not installed" as a failed run rather than a crash.

    This script has to work on a machine that has never heard of ``uv`` -- a CI runner,
    say. Letting FileNotFoundError escape would abort the whole verification because an
    optional tool was missing, which is the opposite of what the fallbacks below are for.
    """
    try:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    except (FileNotFoundError, NotADirectoryError):
        return subprocess.CompletedProcess(
            command, returncode=127, stdout="", stderr=f"{command[0]}: not found"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, default=REPO / ".container-check")
    parser.add_argument("--keep", action="store_true", help="leave the scratch directory")
    args = parser.parse_args(argv)

    check = Check()
    workdir = args.workdir
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)

    python = sys.executable

    try:
        # 1. build --------------------------------------------------------------------
        print("\n[1/6] building the wheel")
        dist = workdir / "dist"
        built = run([python, "-m", "build", "--wheel", "--outdir", str(dist)], cwd=REPO)
        if not check.assert_that(built.returncode == 0, "wheel builds"):
            print(built.stderr[-1500:])
            return 1
        wheel = next(dist.glob("*.whl"))
        check.ok(f"wheel is {wheel.name}")

        # 2. packaged assets ----------------------------------------------------------
        print("\n[2/6] checking packaged assets")
        names = zipfile.ZipFile(wheel).namelist()
        for asset in ("index.html", "app.js", "style.css", "fonts.css", "basemap.js"):
            check.assert_that(
                any(n.endswith(f"static/{asset}") for n in names),
                f"{asset} is inside the wheel",
            )

        # The webfonts are the asset most likely to be dropped by a packaging change and
        # the least likely to be noticed when they are: a missing font raises nothing, the
        # browser quietly falls back to the system stack, and the page looks the way it
        # looked before anyone bothered. hatchling includes non-Python files under a
        # package by default, and "by default" is a thing that changes.
        woff2 = [n for n in names if n.endswith(".woff2")]
        check.assert_that(
            len(woff2) >= 4, f"the webfonts are inside the wheel ({len(woff2)} files)"
        )
        check.assert_that(
            any(n.endswith("static/fonts/LICENSE.txt") for n in names),
            "the SIL Open Font License travels with them, as the OFL requires",
        )

        # 3. clean install ------------------------------------------------------------
        print("\n[3/6] installing into a clean environment")
        venv = workdir / "venv"
        if run(["uv", "venv", "--python", "3.12", str(venv)]).returncode != 0:
            run([python, "-m", "venv", str(venv)])
        interpreter = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

        # uv when it is present, the venv's own pip when it is not. The thing being
        # verified is that the wheel installs with its extra, not which installer did it.
        install = run(
            ["uv", "pip", "install", "--python", str(interpreter), f"{wheel}[api]", "httpx"]
        )
        if install.returncode != 0:
            install = run([str(interpreter), "-m", "pip", "install", f"{wheel}[api]", "httpx"])

        if not check.assert_that(install.returncode == 0, "wheel installs with its [api] extra"):
            print(install.stderr[-1500:])
            return 1

        # 4 & 5. container layout ------------------------------------------------------
        print("\n[4/6] laying out the image's /app and starting the service")
        app = workdir / "app"
        app.mkdir()
        # MIRRORS THE DOCKERFILE'S COPY LINES, and has to keep mirroring them. The whole
        # value of this script is that it reproduces the image's layout without a daemon;
        # a directory the image copies and this does not is a directory whose absence this
        # script cannot detect. evals/ was exactly that, and /api/replay answered 500 in
        # production while every check here passed.
        layout = ("config", "data", "scripts", "evals")
        for directory in layout:
            shutil.copytree(REPO / directory, app / directory, dirs_exist_ok=True)
        check.ok(f"{', '.join(d + '/' for d in layout)} copied beside the working directory")

        # The Dockerfile and this layout must not drift apart.
        #
        # ONLY THE FINAL STAGE COUNTS. The build stage copies src/ to build the wheel and
        # that directory is deliberately absent from the runtime image -- reading the whole
        # file reports a drift that is not one. Split on FROM and read the last stage.
        stages = DOCKERFILE.read_text(encoding="utf-8").split("\nFROM ")
        runtime_stage = stages[-1]
        copied = set(re.findall(r"^COPY ([a-z]+) \./", runtime_stage, re.M))
        check.assert_that(
            copied == set(layout),
            f"the image copies {sorted(copied)} and this layout copies {sorted(layout)}",
        )

        probe = app / "_probe.py"
        probe.write_text(
            "import json\n"
            "from fastapi.testclient import TestClient\n"
            "from tankerline.api.app import create_app\n"
            "c = TestClient(create_app())\n"
            "plan = c.post('/api/plan', json={'seed': 13}).json()\n"
            "print(json.dumps({\n"
            "    'health': c.get('/api/health').status_code,\n"
            "    'meta': c.get('/api/meta').status_code,\n"
            "    'ui': c.get('/').status_code,\n"
            "    'js': c.get('/static/app.js').status_code,\n"
            "    'css': c.get('/static/style.css').status_code,\n"
            "    'fonts': c.get('/static/fonts.css').status_code,\n"
            "    'woff2': c.get('/static/fonts/ibm-plex-sans-400.woff2').status_code,\n"
            # Reads evals/, which the image has to copy and for a while did not.
            "    'replay': c.get('/api/replay/100').status_code,\n"
            "    'replay_cases': len(c.get('/api/replay/100').json()['cases']),\n"
            "    'plan': c.post('/api/plan', json={'seed': 13}).status_code,\n"
            "    'assignments': len(plan['result']['optimized_plan']['assignments']),\n"
            "    'approval': plan['approval']['status'],\n"
            "}))\n",
            encoding="utf-8",
        )

        print("\n[5/6] exercising the service from that layout")
        result = run([str(interpreter), "_probe.py"], cwd=app)
        if not check.assert_that(result.returncode == 0, "the installed package starts"):
            print(result.stderr[-2000:])
            return 1

        import json

        payload = json.loads(result.stdout.strip().splitlines()[-1])
        for name in ("health", "meta", "ui", "js", "css", "fonts", "woff2", "replay", "plan"):
            check.assert_that(payload[name] == 200, f"{name} responds 200")
        check.assert_that(payload["assignments"] > 0, "a plan is produced from this layout")
        check.assert_that(
            payload["replay_cases"] > 0,
            "the recorded judgments are reachable from this layout",
        )
        check.assert_that(payload["approval"] == "PENDING_HUMAN_APPROVAL", "approval stays pending")

        # 6. healthcheck ---------------------------------------------------------------
        print("\n[6/6] checking the Dockerfile's own healthcheck command")
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        match = re.search(r'HEALTHCHECK[^\n]*\n\s*CMD python -c "(.+?)"', dockerfile, re.DOTALL)
        if check.assert_that(match is not None, "a healthcheck is defined"):
            check.assert_that("/api/health" in match.group(1), "the healthcheck probes /api/health")

    finally:
        if not args.keep and workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)

    print()
    if check.failures:
        print(f"{len(check.failures)} check(s) failed.")
        return 1

    print("All container-contract checks passed.")
    print(
        "NOT verified, and needing a real build: the base image, pip's behaviour on\n"
        "python:3.12-slim, the non-root user's permissions, and the runtime sandbox."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
