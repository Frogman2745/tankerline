"""Finding configuration when the package is installed rather than checked out.

This exists because of a real failure. Every resource path resolved relative to
``__file__``, which works perfectly in a development checkout and breaks the moment the
package is installed: ``site-packages/tankerline/config/`` has no repository above it.

Nothing caught it, because the whole test suite runs from the checkout. It surfaced only
when the built wheel was installed into a clean environment -- one step short of the
container, where it would have been a crash on startup with no obvious cause.
"""

from __future__ import annotations

import pytest

from tankerline.paths import (
    ENV_VAR,
    ResourceRootNotFoundError,
    config_dir,
    data_dir,
    evals_dir,
    resource_root,
)


def test_the_root_holds_the_expected_directories() -> None:
    root = resource_root()
    assert (root / "config" / "ops_parameters.yaml").is_file()
    assert (root / "data" / "sources" / "catalog.yaml").is_file()
    assert (root / "evals" / "data").is_dir()


def test_the_helpers_agree_with_the_root() -> None:
    root = resource_root()
    assert config_dir() == root / "config"
    assert data_dir() == root / "data"
    assert evals_dir() == root / "evals"


def test_an_explicit_root_is_honoured(tmp_path, monkeypatch) -> None:
    """The deployment case: files placed somewhere deliberate."""
    (tmp_path / "config").mkdir()
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    resource_root.cache_clear()
    try:
        assert resource_root() == tmp_path.resolve()
    finally:
        resource_root.cache_clear()


def test_an_explicit_root_without_config_is_refused(tmp_path, monkeypatch) -> None:
    """Pointing at the wrong directory should say so, not fail later and elsewhere."""
    monkeypatch.setenv(ENV_VAR, str(tmp_path))
    resource_root.cache_clear()
    try:
        with pytest.raises(ResourceRootNotFoundError, match="does not contain a config"):
            resource_root()
    finally:
        resource_root.cache_clear()


def test_the_working_directory_is_used_when_it_holds_the_config(tmp_path, monkeypatch) -> None:
    """The container case: the image copies config/ next to WORKDIR and the installed
    wheel finds it without knowing where it was installed from."""
    (tmp_path / "config").mkdir()
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    resource_root.cache_clear()
    try:
        assert resource_root() == tmp_path.resolve()
    finally:
        resource_root.cache_clear()


def test_the_error_names_everywhere_it_looked(tmp_path, monkeypatch) -> None:
    """A missing-path error that does not say where it searched is a puzzle, not a report."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tankerline.paths._looks_like_root", lambda candidate: False)
    resource_root.cache_clear()
    try:
        with pytest.raises(ResourceRootNotFoundError) as error:
            resource_root()
        message = str(error.value)
        assert ENV_VAR in message
        assert "working directory" in message
        assert "TANKERLINE_ROOT" in message
    finally:
        resource_root.cache_clear()
