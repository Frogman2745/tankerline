"""Scan the working tree and the whole git history for committed secrets.

    python scripts/scan_secrets.py
    python scripts/scan_secrets.py --json

Run before making a repository public, and keep running it: a secret removed from the
working tree is still in the history, and `git log -p | grep` only searches commits
reachable from HEAD. This walks **every blob in the object database**, which includes
dangling objects from amended and rebased commits — the ones a tidy-looking history hides.

Patterns are high-signal by design. A scanner that flags every forty-character hex string
trains you to ignore it, and an ignored scanner is worse than none. Known-safe values in
this repository (SHA-256 document checksums, git object ids) are allow-listed by name
rather than by loosening the patterns.

Exit codes: 0 clean, 1 findings, 2 could not run.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

#: (name, compiled pattern, why it matters). Ordered most to least alarming.
PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "anthropic-api-key",
        re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
        "Anthropic API key",
    ),
    (
        "openai-api-key",
        re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
        "OpenAI-style API key",
    ),
    (
        "github-token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
        "GitHub personal access / OAuth token",
    ),
    (
        "aws-access-key-id",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "AWS access key id",
    ),
    (
        "aws-secret-key",
        re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}"),
        "AWS secret access key",
    ),
    (
        "google-api-key",
        re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
        "Google API key",
    ),
    (
        "slack-token",
        re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"),
        "Slack token",
    ),
    (
        "private-key-block",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
        "private key block",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
        "JSON Web Token",
    ),
    (
        "connection-string-password",
        re.compile(
            r"(?i)\b(?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis)://[^\s:@/]+:[^\s@/]+@"
        ),
        "database URL with an inline password",
    ),
    (
        "assigned-secret",
        # An assignment whose value looks like a real credential: long, mixed, and not a
        # placeholder. Deliberately narrow -- see ALLOWED_VALUES for what is excluded.
        re.compile(
            r"(?i)\b(?:api[_\-]?key|secret|passwd|password|token|credential)\b"
            r"\s*[=:]\s*['\"]([A-Za-z0-9/+=_\-]{16,})['\"]"
        ),
        "hardcoded credential assignment",
    ),
]

#: Values that match a pattern but are demonstrably not secrets in this repository.
ALLOWED_VALUES = {
    "your-api-key-here",
    "placeholder",
    "changeme",
    "xxxxxxxxxxxxxxxx",
    # A pytest fixture value from tests/test_api_limits.py, present in three history blobs
    # (commits cd135f7, 1d39061, 46641c2). Verified by reading each blob: one line apiece,
    # a bearer token handed to an in-process TestClient and never to anything that could
    # authenticate it. The working tree now generates the value instead, so no new blob
    # carries the pattern -- this entry covers the three that already exist.
    #
    # Allow-listed BY VALUE rather than by rewriting published history. The string is not a
    # secret, and rewriting shared history to hide a non-secret is a worse practice than an
    # entry somebody can audit. Not added to ALLOWED_PATHS, which stays empty: excusing a
    # whole file is how a real credential eventually gets skipped.
    "test-token-not-a-real-secret",
}

#: Paths whose contents are expected to contain credential-shaped strings. Kept empty on
#: purpose: an allow-list of paths is how a real secret eventually gets skipped. Add here
#: only with a comment explaining why the file cannot hold a live credential.
ALLOWED_PATHS: set[str] = set()

#: Environment variable NAMES are not secrets. Reading one is exactly the right pattern.
NAME_ONLY = re.compile(r"(?:environ|getenv|os\.environ\.get)\s*[\[(]\s*['\"][A-Z_]+['\"]")


@dataclass
class Finding:
    where: str
    pattern: str
    why: str
    excerpt: str


def _run(command: list[str]) -> str:
    result = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(command[:3])}: {result.stderr[:300]}")
    return result.stdout


def _redact(match: str) -> str:
    """Never print a secret in full, even one we are reporting."""
    if len(match) <= 12:
        return match[:3] + "…"
    return f"{match[:6]}…{match[-4:]} ({len(match)} chars)"


def scan_text(text: str, where: str) -> list[Finding]:
    findings: list[Finding] = []
    for name, pattern, why in PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(1) if match.groups() else match.group(0)
            if value.lower() in ALLOWED_VALUES:
                continue
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            line = text[line_start : line_end if line_end != -1 else len(text)]
            if NAME_ONLY.search(line):
                continue
            findings.append(Finding(where=where, pattern=name, why=why, excerpt=_redact(value)))
    return findings


def scan_working_tree() -> list[Finding]:
    findings: list[Finding] = []
    for path in _run(["git", "ls-files"]).splitlines():
        if path in ALLOWED_PATHS:
            continue
        full = REPO / path
        try:
            text = full.read_text(encoding="utf-8", errors="ignore")
        except (OSError, UnicodeError):
            continue
        findings.extend(scan_text(text, f"tree:{path}"))
    return findings


def scan_history() -> tuple[list[Finding], int]:
    """Every blob in the object database, not just those reachable from HEAD.

    `git log -p` only walks reachable commits. A secret committed and then amended away
    survives as a dangling blob, and that is precisely the case worth catching.
    """
    listing = _run(["git", "cat-file", "--batch-check", "--batch-all-objects"])
    blobs = [
        line.split()[0]
        for line in listing.splitlines()
        if len(line.split()) >= 3 and line.split()[1] == "blob" and int(line.split()[2]) < 2_000_000
    ]

    findings: list[Finding] = []
    for sha in blobs:
        content = subprocess.run(
            ["git", "cat-file", "blob", sha],
            cwd=REPO,
            capture_output=True,
        ).stdout.decode("utf-8", errors="ignore")
        findings.extend(scan_text(content, f"blob:{sha[:10]}"))
    return findings, len(blobs)


def scan_tracked_binaries() -> list[str]:
    """Binaries a public repository probably should not carry."""
    suspicious = []
    for path in _run(["git", "ls-files"]).splitlines():
        if Path(path).suffix.lower() in {
            ".pdf",
            ".zip",
            ".csv",
            ".pkl",
            ".db",
            ".sqlite",
            ".pem",
            ".key",
            ".p12",
            ".env",
        }:
            suspicious.append(path)
    return suspicious


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        tree = scan_working_tree()
        history, blob_count = scan_history()
        binaries = scan_tracked_binaries()
    except RuntimeError as error:
        print(f"could not scan: {error}", file=sys.stderr)
        return 2

    findings = tree + history

    if args.json:
        print(
            json.dumps(
                {
                    "findings": [asdict(f) for f in findings],
                    "blobs_scanned": blob_count,
                    "suspicious_tracked_files": binaries,
                },
                indent=2,
            )
        )
        return 1 if findings or binaries else 0

    print("Secret scan")
    print("=" * 66)
    print(f"working tree : {len(tree)} finding(s)")
    print(f"history      : {len(history)} finding(s) across {blob_count} blobs")
    print("               (every blob in the object database, not just reachable ones)")
    print()

    if findings:
        print("FINDINGS — treat every one as live until proven otherwise:")
        for finding in findings:
            print(f"  [{finding.pattern}] {finding.where}")
            print(f"      {finding.why}: {finding.excerpt}")
        print()

    if binaries:
        print("Tracked files of a type worth a second look before going public:")
        for path in binaries:
            print(f"  {path}")
        print()

    if not findings and not binaries:
        print("Clean. No credential-shaped strings in the tree or in any blob.")
        print()
        print("What this does NOT prove: that no secret exists in a form these patterns")
        print("do not match. It is a floor, not a guarantee.")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
