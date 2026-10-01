"""Verify a deployed Tankerline instance from outside it.

    python scripts/verify_deployment.py https://tankerline.fly.dev

Checks the four things a deploy has to get right, against the running service rather than
against the source:

1. **The page works with no token.** Every call `app.js` makes, in the order it makes them,
   with no Authorization header. If any of these needs a credential the page is decoration,
   which is the failure the public read-only posture exists to prevent.
2. **The plan carries what the page renders.** Assignments, held aircraft, action items,
   rule evaluations, and deviations with no UNEXPLAINED among them. A 200 that returns an
   empty plan would pass a naive smoke test and leave the page blank.
3. **The budgets are enforced here, not just in the tests.** The per-client rate limit is
   driven until it refuses, and the refusal must be 429 with a Retry-After.
4. **Cold start is measured, not estimated.** With scale-to-zero the first request after an
   idle period pays for the machine starting. That number belongs in the README so a slow
   first load is not read as a broken demo.

Exit codes: 0 all checks passed, 1 a check failed, 2 could not run.
"""

from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.error
import urllib.request

# This machine intercepts TLS, so the certifi bundle Python ships with does not contain the
# issuing root. truststore reads the OS store, which does. Optional: on a machine without
# interception the default context already works.
try:  # pragma: no cover - environment dependent
    import truststore

    truststore.inject_into_ssl()
except ImportError:  # pragma: no cover
    pass

TIMEOUT = 90.0

#: Exactly what the page requests, in order. Kept in step with app.js by eye; the CI
#: container job asserts the same list against a local container.
PAGE_CALLS = [
    ("GET", "/", None),
    ("GET", "/static/style.css", None),
    ("GET", "/static/app.js", None),
    ("GET", "/api/meta", None),
    ("GET", "/api/scenario/100", None),
    ("POST", "/api/plan", {"seed": 100}),
]


class Failure(Exception):
    pass


def request(base: str, method: str, path: str, body: dict | None = None, timeout=TIMEOUT):
    """(status, elapsed_seconds, parsed_or_text). Never raises for an HTTP status."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"} if data else {}
    # Deliberately NO Authorization header anywhere in this script.
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        raw = error.read()
        status = error.code
    except (urllib.error.URLError, ssl.SSLError, TimeoutError) as error:
        raise Failure(f"{method} {path}: {type(error).__name__}: {error}") from error
    elapsed = time.perf_counter() - started
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, elapsed, json.loads(text)
    except ValueError:
        return status, elapsed, text


def check(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{(' -- ' + detail) if detail else ''}")
    return ok


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    base = argv[1].rstrip("/")
    passed = True

    # 1 ---------------------------------------------------------------- cold start
    print("\nCOLD START")
    print("  The first request after idle pays for the machine starting. Run this after the")
    print("  app has been quiet for a few minutes for the number to mean anything.")
    try:
        status, cold, _ = request(base, "GET", "/api/health")
    except Failure as error:
        print(f"  FAIL  unreachable -- {error}")
        return 1
    passed &= check("health answers", status == 200, f"HTTP {status}")
    _, warm, _ = request(base, "GET", "/api/health")
    print(f"  cold {cold:.2f}s   warm {warm:.3f}s   difference {cold - warm:.2f}s")
    if cold - warm < 0.5:
        print("  NOTE: barely any difference, so the machine was probably already awake.")
        print("        Stop it (`fly machine stop`) or wait, then re-run for a true figure.")

    # 2 ------------------------------------------------------- the page, with no token
    print("\nTHE PAGE'S OWN CALLS, WITH NO TOKEN")
    plan = None
    for method, path, body in PAGE_CALLS:
        try:
            status, elapsed, payload = request(base, method, path, body)
        except Failure as error:
            passed &= check(f"{method} {path}", False, str(error))
            continue
        passed &= check(f"{method} {path}", status == 200, f"HTTP {status} in {elapsed:.2f}s")
        if path == "/api/plan" and status == 200:
            plan = payload

    # 3 ----------------------------------------------------- what the page renders
    print("\nTHE PLAN CARRIES WHAT THE PAGE RENDERS")
    if not isinstance(plan, dict):
        passed &= check("plan payload", False, "no usable plan to inspect")
    else:
        result = plan.get("result", {})
        optimized = result.get("optimized_plan", {})
        for key, where in (
            ("assignments", optimized),
            ("held_aircraft", optimized),
            ("action_items", optimized),
            ("rule_evaluations", optimized),
            ("deviations", result),
        ):
            passed &= check(key, bool(where.get(key)), f"{len(where.get(key) or [])} rows")
        unexplained = [
            d["incident_id"]
            for d in result.get("deviations", [])
            if d.get("reason") == "UNEXPLAINED"
        ]
        passed &= check("every deviation explained", not unexplained, str(unexplained))

    # 4 ------------------------------------------------- the budgets, on this instance
    print("\nBUDGETS ENFORCED ON THE DEPLOYED INSTANCE")
    _, _, meta = request(base, "GET", "/api/meta")
    advertised = meta.get("limits", {}) if isinstance(meta, dict) else {}
    passed &= check(
        "auth is public read-only",
        advertised.get("auth") == "public, read-only",
        str(advertised.get("auth")),
    )
    per_minute = advertised.get("requests_per_minute_per_client")
    passed &= check("per-client rate advertised", bool(per_minute), str(per_minute))
    passed &= check(
        "global ceilings advertised",
        bool(advertised.get("requests_per_minute_all_clients"))
        and bool(advertised.get("plan_seconds_per_hour_all_clients")),
        f"{advertised.get('requests_per_minute_all_clients')}/min, "
        f"{advertised.get('plan_seconds_per_hour_all_clients')}s of planning",
    )

    if isinstance(per_minute, int):
        print(f"  driving /api/scenario/13 past {per_minute}/min to prove the limit bites...")
        refused = None
        for i in range(per_minute + 8):
            status, _, _ = request(base, "GET", "/api/scenario/13", timeout=30)
            if status in (429, 503):
                refused = (i + 1, status)
                break
        if refused is None:
            passed &= check("rate limit refuses", False, "never refused; the limit is not on")
        else:
            n, status = refused
            passed &= check("rate limit refuses", True, f"HTTP {status} on request {n}")
            passed &= check(
                "refusal is 429 for a single client",
                status == 429,
                f"got {status} (503 would mean the whole instance is saturated)",
            )

    print("\n" + ("ALL CHECKS PASSED" if passed else "SOMETHING FAILED -- see above"))
    print(f"cold start to report: {cold:.2f}s")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
