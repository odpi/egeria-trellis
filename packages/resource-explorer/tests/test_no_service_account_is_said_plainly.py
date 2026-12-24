"""With no service account set, the log names the setting and shows no error trace: nothing is broken, a setting is missing."""
from __future__ import annotations

import logging
import threading

import pytest

from resource_explorer import bootstrap, egeria_resync
from resource_explorer.egeria_clients import NoServiceAccount


class _OnePass(threading.Event):
    def wait(self, timeout=None):
        self.set()
        return True


def _refuse(error):
    def run(*args, **kwargs):
        raise error
    return run


@pytest.mark.parametrize("error,traced", [(NoServiceAccount(), False), (RuntimeError("broken"), True)])
def test_the_background_checks(monkeypatch, caplog, tmp_path, error, traced):
    for name in ("_data_class_pass", "_purposes_pass", "check_prefect_pool_workers"):
        monkeypatch.setattr(bootstrap, name, lambda *a, **k: None)
    monkeypatch.setattr(bootstrap, "_wait_for_next_pass", lambda interval, stop: stop.set())
    monkeypatch.setattr(bootstrap, "check_and_heal", _refuse(error))
    monkeypatch.setattr(egeria_resync, "scan_and_clear", _refuse(error))
    monkeypatch.setattr("resource_explorer.omsecrets_reproject.heal_missing", lambda *a, **k: None)
    monkeypatch.setattr(egeria_resync, "_status", dict(egeria_resync._status))
    with caplog.at_level(logging.WARNING):
        bootstrap._loop(tmp_path, 1, threading.Event())
        egeria_resync._loop(1, _OnePass())
    said = [r for r in caplog.records if r.name in (bootstrap.log.name, egeria_resync.log.name)]
    assert len(said) == 2 and all(bool(r.exc_info) is traced for r in said)
    assert traced or all("RE_DAEMON_USER_ID not set" in r.getMessage() and r.levelno == logging.WARNING for r in said)
    assert egeria_resync._status["last_error"] == str(error)
