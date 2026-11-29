"""TR-140: `make prefect-down` stops an orphaned worker that detached with setsid, by its recorded process group.

A process started in a new session/process group (setsid) whose parent then exits is re-parented to init, so the
`pgrep -P` tree walk from the recorded pid (TR-68) no longer reaches it and it survived prefect_down. prefect_up.sh now
records `pid`, `pgid=` and `start=` (the pid's `ps -o lstart=`), and prefect_down.sh stops the verified pid's tree plus
the live members of its group. B3 safety: the caller's own process group, group 0 and group 1 are never signalled, a pid
whose start time differs from the recorded one (a reused pid) is never signalled, and nothing is selected by name.
Offline; no real Prefect: the "worker" is a small bash tree whose command line reads like prefect_up.sh's wrapper.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prefect_down.sh"
UP_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prefect_up.sh"
WORKER_LINE = "# uv run --package resource-explorer resource-explorer prefect worker --pool p"


@pytest.fixture
def home(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "prefect_down.sh")
    (tmp_path / ".prefect-run").mkdir()
    return tmp_path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def _start(pid: int) -> str:
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout
    return " ".join(out.split())


def _record(home: Path, name: str, pid: int, pgid: int | None = None, start: str | None = None):
    """Write a pid file the way prefect_up.sh's _record does."""
    pgid = os.getpgid(pid) if pgid is None else pgid
    start = _start(pid) if start is None else start
    (home / ".prefect-run" / f"{name}.pid").write_text(f"{pid}\npgid={pgid}\nstart={start}\n")


def _wait_file(path: Path) -> int:
    for _ in range(100):
        if path.exists() and path.read_text().strip():
            return int(path.read_text())
        time.sleep(0.05)
    raise AssertionError(f"{path} never written")


def _down(home: Path, **kw):
    env = {**os.environ, "PREFECT_DOWN_WAIT": "3", "PREFECT_DOWN_KILL_WAIT": "2"}
    return subprocess.run(["bash", str(home / "scripts" / "prefect_down.sh")], capture_output=True, text=True,
                          env=env, timeout=60, **kw)


def _reap(*pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, TypeError):
            pass


def _prefect_child(tag: str) -> str:
    """A bash child whose command line still says `prefect worker` (bash -c with two commands does not exec sleep)."""
    return f"bash -c '{WORKER_LINE} {tag}\nsleep 300; :'"


def _setsid_leader_with_orphan(home: Path, **popen):
    """A setsid'd leader (new session + group, like prefect_up.sh's `set -m` job) that starts a worker child and exits
    once the pid file is written: the child is re-parented to init but stays in the leader's group. Returns
    (leader, child pid)."""
    kid, go = home / "kid", home / "go"
    leader = subprocess.Popen(
        ["bash", "-c", f"{WORKER_LINE}\n{_prefect_child('orphan')} & echo $! > {kid}\n"
                       f"while [ ! -f {go} ]; do sleep 0.05; done; exit 0"], **(popen or {"start_new_session": True}))
    child = _wait_file(kid)
    _record(home, "worker", leader.pid)
    go.write_text("1")
    leader.wait(timeout=10)
    time.sleep(0.2)
    return leader, child


def test_up_records_the_pid_its_group_and_its_start_time():
    text = UP_SCRIPT.read_text()
    assert text.count("\n  set -m\n") == 2 and text.count("  _record ") == 2
    assert "pgid=%s" in text and "start=%s" in text
    assert 'echo $! > "$STATE_DIR' not in text                      # no one-line pid file is written any more
    # Under set -m a background job keeps the terminal as stdin, so each launch must redirect it (no SIGTTIN stop).
    assert text.count('< /dev/null > "$STATE_DIR/') == 2
    assert '< /dev/null > "$STATE_DIR/server.log" 2>&1 &' in text
    assert '< /dev/null > "$STATE_DIR/worker.log" 2>&1 &' in text


def test_an_orphaned_setsid_worker_is_stopped_by_its_group(home):
    leader, child = _setsid_leader_with_orphan(home)
    try:
        assert _alive(child) and not _alive(leader.pid)
        out = _down(home)
        time.sleep(0.2)
        assert not _alive(child), out.stdout + out.stderr
        assert f"Stopped worker (orphaned process group {leader.pid}" in out.stdout
        assert not (home / ".prefect-run" / "worker.pid").exists()
        assert out.returncode == 0
    finally:
        _reap(child)


def test_a_grandchild_orphaned_inside_a_live_workers_group_is_stopped(home):
    """The leader is alive; a grandchild whose own parent exited is outside the pgrep -P tree but in the group."""
    gk = home / "gk"
    leader = subprocess.Popen(
        ["bash", "-c", f"{WORKER_LINE}\n( {_prefect_child('grandchild')} & echo $! > {gk}; exit 0 ) & wait; sleep 300; :"],
        start_new_session=True)
    grandchild = _wait_file(gk)
    time.sleep(0.3)
    _record(home, "worker", leader.pid)
    try:
        tree = subprocess.run(["pgrep", "-P", str(leader.pid)], capture_output=True, text=True).stdout.split()
        assert str(grandchild) not in tree                        # what TR-68's tree walk could not see
        out = _down(home)
        leader.wait(timeout=10)
        time.sleep(0.2)
        assert not _alive(leader.pid) and not _alive(grandchild), out.stdout + out.stderr
        assert "Stopped worker (pid" in out.stdout
    finally:
        _reap(leader.pid, grandchild)


def test_an_unrelated_process_with_a_similar_name_is_untouched(home):
    leader, child = _setsid_leader_with_orphan(home)
    lookalike = subprocess.Popen(["bash", "-c", f"{WORKER_LINE} lookalike\nsleep 300; :"], start_new_session=True)
    try:
        time.sleep(0.2)
        out = _down(home)
        time.sleep(0.2)
        assert not _alive(child), out.stdout
        assert _alive(lookalike.pid), "a process was stopped for its name alone"
    finally:
        _reap(child, lookalike.pid)


def test_a_reused_pid_with_a_prefect_like_command_line_is_untouched(home):
    """Pid reuse: the pid file's pid is alive and even reads like a worker, but its start time is not the recorded one."""
    proc = subprocess.Popen(["bash", "-c", f"{WORKER_LINE}\nsleep 300; :"], start_new_session=True)
    time.sleep(0.2)
    _record(home, "worker", proc.pid, start="Thu Jan  1 00:00:00 1970")
    try:
        out = _down(home)
        time.sleep(0.2)
        assert _alive(proc.pid), "a reused pid was signalled"
        assert f"pid {proc.pid} was reused by another process" in out.stdout
        assert "Stopped worker" not in out.stdout
        assert not (home / ".prefect-run" / "worker.pid").exists()
        assert out.returncode == 0
    finally:
        _reap(proc.pid)


def test_a_reused_pid_leaves_its_group_untouched_too(home):
    proc = subprocess.Popen(["bash", "-c", f"{WORKER_LINE}\n{_prefect_child('member')} & wait"], start_new_session=True)
    time.sleep(0.3)
    kids = [int(k) for k in subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()]
    _record(home, "worker", proc.pid, start="Thu Jan  1 00:00:00 1970")
    try:
        _down(home)
        time.sleep(0.2)
        assert _alive(proc.pid) and kids and all(_alive(k) for k in kids)
    finally:
        _reap(proc.pid, *kids)


def test_a_dead_leader_whose_group_holds_no_prefect_process_is_untouched(home):
    kid, go = home / "kid", home / "go"
    leader = subprocess.Popen(["bash", "-c", f"{WORKER_LINE}\nsleep 300 & echo $! > {kid}\n"
                                             f"while [ ! -f {go} ]; do sleep 0.05; done; exit 0"],
                              start_new_session=True)
    child = _wait_file(kid)
    _record(home, "worker", leader.pid)
    go.write_text("1")
    leader.wait(timeout=10)
    try:
        out = _down(home)
        time.sleep(0.2)
        assert _alive(child)
        assert "holds no Prefect worker process; not touching it" in out.stdout
    finally:
        _reap(child)


def test_the_callers_own_group_is_never_signalled_for_orphans(home):
    """B3: the recorded group is the group prefect_down itself runs in: it is not signalled, not even its orphans."""
    leader, child = _setsid_leader_with_orphan(home, process_group=0)       # same session, a group of its own
    try:
        assert not _alive(leader.pid) and os.getpgid(child) == leader.pid
        out = _down(home, process_group=leader.pid)                          # the script joins that group
        time.sleep(0.2)
        assert out.returncode == 0, (out.returncode, out.stdout, out.stderr)  # it did not signal itself
        assert _alive(child), "the caller's own process group was signalled"
        assert "worker not running" in out.stdout
    finally:
        _reap(child)


def test_the_callers_own_group_is_never_signalled_for_a_live_worker(home):
    """B3: the worker leads the caller's own group: its tree is stopped pid by pid, the rest of the group is left."""
    leader = subprocess.Popen(["bash", "-c", f"{WORKER_LINE}\nsleep 300; :"], process_group=0)
    time.sleep(0.2)
    bystander = subprocess.Popen(["bash", "-c", f"{WORKER_LINE} bystander\nsleep 300; :"], process_group=leader.pid)
    _record(home, "worker", leader.pid)
    try:
        out = _down(home, process_group=leader.pid)
        leader.wait(timeout=10)
        time.sleep(0.2)
        assert out.returncode == 0, (out.returncode, out.stdout, out.stderr)
        assert not _alive(leader.pid) and "Stopped worker (pid" in out.stdout
        assert _alive(bystander.pid), "a member of the caller's own group was signalled"
    finally:
        _reap(leader.pid, bystander.pid)


@pytest.mark.parametrize("group", ["0", "1"])
def test_group_0_and_1_are_never_signalled(home, group):
    """A pid file naming group 0 or 1 for a dead pid: nothing is signalled (the script and this test survive)."""
    (home / ".prefect-run" / "worker.pid").write_text(f"{group}\npgid={group}\nstart=Thu Jan  1 00:00:00 1970\n")
    sentinel = subprocess.Popen(["sleep", "300"])
    try:
        out = _down(home)
        assert out.returncode == 0 and _alive(sentinel.pid)
        assert "Stopped worker" not in out.stdout
    finally:
        _reap(sentinel.pid)


def test_a_worker_that_ignores_term_gets_kill_after_the_grace_period(home):
    leader = subprocess.Popen(["bash", "-c", f"{WORKER_LINE}\ntrap '' TERM; while :; do sleep 0.1; done"],
                              start_new_session=True)
    time.sleep(0.3)
    _record(home, "worker", leader.pid)
    try:
        t0 = time.monotonic()
        out = _down(home)
        assert time.monotonic() - t0 >= 3                      # PREFECT_DOWN_WAIT=3 of grace before KILL
        leader.wait(timeout=10)
        assert leader.returncode == -signal.SIGKILL
        assert "still running 3s after SIGTERM" in out.stdout and "after SIGKILL" in out.stdout
        assert out.returncode == 0 and not (home / ".prefect-run" / "worker.pid").exists()
    finally:
        _reap(leader.pid)
