"""A configured-only Egeria mount map (EGERIA_MOUNT_MAP_ONLY).

When set, the map is the configured pairs and nothing else: `docker inspect` is not run (no subprocess) and the quickstart
compose file is not looked for or read. The default is unchanged: configured pairs topped up from docker and the compose
file (those tests stay in test_files2_fix_round_1.py). Nothing here reaches docker or a real compose file.
"""
from __future__ import annotations

import logging
import subprocess
import types
from unittest.mock import create_autospec

import pytest

from resource_explorer import egeria_mounts
from resource_explorer.config import EgeriaConfig


class Touched(BaseException):
    """A BaseException so no `except` in build_mount_map can swallow it: a source that is touched fails the test."""


COMPOSE = """
services:
  egeria-main:
    volumes:
      - ../../exchange/landing-area:/deployments/landing-area
"""


def _raising_inspect():
    fake = create_autospec(egeria_mounts._REAL_DOCKER_INSPECT, spec_set=True,
                           side_effect=Touched("docker inspect was called"))
    return fake


@pytest.fixture
def compose_that_must_not_be_read(tmp_path, monkeypatch):
    """A real compose file that WOULD add a pair, with every way of reading it made to fail loudly."""
    d = tmp_path / "ws" / "compose-configs" / "egeria-quickstart"
    d.mkdir(parents=True)
    f = d / "egeria-quickstart.yaml"
    f.write_text(COMPOSE)

    def _boom(*_a, **_k):
        raise Touched("the compose file was looked for or read")

    monkeypatch.setattr(egeria_mounts, "find_compose_file", _boom)
    monkeypatch.setattr(egeria_mounts, "compose_volumes", _boom)
    monkeypatch.setattr(subprocess, "run", create_autospec(subprocess.run, side_effect=Touched("a subprocess was run")))
    return f


def test_configured_only_uses_the_configured_pairs_and_touches_neither_source(compose_that_must_not_be_read):
    inspect = _raising_inspect()
    pairs = egeria_mounts.build_mount_map(configured="/a=/deployments/a, /b=/deployments/b",
                                          compose_setting=str(compose_that_must_not_be_read), inspect=inspect,
                                          today="2026-12-03", configured_only=True)
    assert [(p.host_prefix, p.container_prefix, p.source, p.read_on) for p in pairs] == [
        ("/a", "/deployments/a", "configured", "2026-12-03"), ("/b", "/deployments/b", "configured", "2026-12-03")]
    inspect.assert_not_called()


def test_configured_only_does_not_fall_back_to_the_real_docker_inspect(compose_that_must_not_be_read, monkeypatch):
    """No `inspect` passed: the module's own docker_inspect_mounts must not be reached either."""
    monkeypatch.setattr(egeria_mounts, "docker_inspect_mounts", _raising_inspect())
    pairs = egeria_mounts.build_mount_map(configured='{"/x": "/deployments/x"}', configured_only=True)
    assert [(p.host_prefix, p.container_prefix) for p in pairs] == [("/x", "/deployments/x")]


def test_configured_only_with_nothing_configured_is_the_empty_map_not_an_error(compose_that_must_not_be_read, caplog):
    with caplog.at_level(logging.INFO, logger="resource_explorer.egeria_mounts"):
        assert egeria_mounts.build_mount_map(inspect=_raising_inspect(), configured_only=True) == []
    assert any("configured only" in r.getMessage() for r in caplog.records)


def test_the_default_still_tops_up_from_docker_and_compose(tmp_path):
    """configured_only defaults to False: the existing top-up is unchanged (one guard here; the full set of source and
    precedence tests is in test_files2_fix_round_1.py)."""
    d = tmp_path / "ws" / "compose-configs" / "egeria-quickstart"
    d.mkdir(parents=True)
    (d / "egeria-quickstart.yaml").write_text(COMPOSE)
    inspect = create_autospec(egeria_mounts._REAL_DOCKER_INSPECT, spec_set=True,
                              return_value=[{"Source": "/d", "Destination": "/deployments/d"}])
    pairs = egeria_mounts.build_mount_map(configured="/a=/deployments/a", compose_setting=str(d / "egeria-quickstart.yaml"),
                                          inspect=inspect)
    inspect.assert_called_once_with("quickstart-egeria-main")
    assert {p.source for p in pairs} == {"configured", "read from quickstart-egeria-main mounts",
                                         "read from the quickstart compose file"}


# ── the setting ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_setting_defaults_to_false(monkeypatch):
    monkeypatch.delenv("EGERIA_MOUNT_MAP_ONLY", raising=False)
    assert EgeriaConfig(_env_file=None).mount_map_only is False


@pytest.mark.parametrize("raw, want", [("true", True), ("1", True), ("false", False), ("0", False)])
def test_the_setting_parses_true_and_false(monkeypatch, raw, want):
    monkeypatch.setenv("EGERIA_MOUNT_MAP_ONLY", raw)
    assert EgeriaConfig(_env_file=None).mount_map_only is want


@pytest.mark.parametrize("only, want_docker_called", [(True, False), (False, True)])
def test_load_at_start_passes_the_setting(monkeypatch, caplog, only, want_docker_called):
    monkeypatch.delenv("EGERIA_MOUNT_MAP_ONLY", raising=False)
    monkeypatch.delenv("EGERIA_MOUNT_MAP", raising=False)
    egeria = EgeriaConfig(_env_file=None)
    egeria.mount_map = "/a=/deployments/a"
    egeria.mount_map_only = only
    monkeypatch.setattr("resource_explorer.config.get_config", lambda: types.SimpleNamespace(egeria=egeria))
    inspect = create_autospec(egeria_mounts._REAL_DOCKER_INSPECT, spec_set=True,
                              return_value=[{"Source": "/d", "Destination": "/deployments/d"}])
    monkeypatch.setattr(egeria_mounts, "docker_inspect_mounts", inspect)
    egeria_mounts.reset_for_tests()
    with caplog.at_level(logging.INFO, logger="resource_explorer.egeria_mounts"):
        pairs = egeria_mounts.load_at_start()
    assert inspect.called is want_docker_called
    hosts = {p.host_prefix for p in pairs}
    assert hosts == ({"/a"} if only else {"/a", "/d"})
    start_lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Egeria mount map")]
    assert len(start_lines) == 1 and (("(configured only)" in start_lines[0]) is only)
