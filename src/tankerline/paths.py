"""Finding configuration and reference data, wherever the package is installed from.

Tankerline reads files that are deliberately *not* part of the Python package: operational
parameters, supervision rules, the source catalog, the transcribed base tables. Keeping
them outside the wheel is the point — changing a parameter should not require rebuilding
and redeploying code, and an operational limit buried in a wheel is an operational limit
nobody will edit.

The cost is that they have to be found. Resolving them relative to ``__file__`` works in a
development checkout and silently breaks the moment the package is installed, because
``site-packages/tankerline/config/`` has no repository above it. That failure surfaces
only in a container, which is the worst place to discover it.

So the root is resolved in order:

1. ``TANKERLINE_ROOT``, for deployments that put the files somewhere deliberate.
2. The working directory, if it holds a ``config/`` directory. This is the container case:
   the image copies ``config/`` and ``data/`` next to a ``WORKDIR`` and the installed
   wheel finds them.
3. The repository root above this file, for a development checkout.

If none of those holds the files, the error says all three rather than reporting a missing
path with no explanation of where it was looking.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

#: Directories a valid root must contain.
REQUIRED = ("config",)

ENV_VAR = "TANKERLINE_ROOT"


class ResourceRootNotFoundError(FileNotFoundError):
    """Configuration and reference data could not be located."""


def _looks_like_root(candidate: Path) -> bool:
    return all((candidate / name).is_dir() for name in REQUIRED)


@cache
def resource_root() -> Path:
    """The directory holding ``config/``, ``data/`` and ``evals/``."""
    override = os.environ.get(ENV_VAR)
    if override:
        candidate = Path(override).expanduser().resolve()
        if not _looks_like_root(candidate):
            raise ResourceRootNotFoundError(
                f"{ENV_VAR}={override} does not contain a config/ directory."
            )
        return candidate

    working = Path.cwd().resolve()
    if _looks_like_root(working):
        return working

    # src/tankerline/paths.py -> src/tankerline -> src -> repository root
    checkout = Path(__file__).resolve().parents[2]
    if _looks_like_root(checkout):
        return checkout

    raise ResourceRootNotFoundError(
        "Could not locate Tankerline's configuration. Looked at:\n"
        f"  1. ${ENV_VAR} (unset)\n"
        f"  2. the working directory, {working}\n"
        f"  3. the checkout above the package, {checkout}\n"
        "Set TANKERLINE_ROOT to the directory containing config/ and data/, or run from "
        "that directory."
    )


def config_dir() -> Path:
    return resource_root() / "config"


def data_dir() -> Path:
    return resource_root() / "data"


def evals_dir() -> Path:
    return resource_root() / "evals"
