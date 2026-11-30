#!/usr/bin/env bash
# Stops exactly what scripts/prefect_up.sh started (tracked via .prefect-run/*.pid).
# Does nothing to a Prefect server/worker that script didn't start itself.
#
# The pid file holds the PID of `nohup env ... uv run ... prefect worker`, a wrapper: the `prefect worker` process it
# spawned is a CHILD (TR-68). Killing the wrapper alone left that child running while this printed "Stopped", so the
# whole tree is stopped here (children first), and "Stopped" is printed only once every process in it is gone.
# A pid file whose pid is no longer a Prefect process (a stale file; the pid was reused) is reported and removed, and nothing
# is killed (W-68-1).
#
# TR-140: a process that detaches with setsid (a new session and process group) and whose parent then exits is
# re-parented to init, so the `pgrep -P` walk above no longer reaches it and it survived prefect_down. prefect_up.sh now
# starts each process as the leader of its own process group and records that group and the leader's start time:
#     line 1: pid        line 2: pgid=<pgid>        line 3: start=<ps -o lstart= of the pid>
# (a one-line pid file from before TR-140 is still read, with the W-68-1 command-line check alone). What is stopped is
# the verified pid's tree PLUS every live member of its process group, and of any group a member of that tree leads
# (a setsid'd child), so a member whose parent is gone is still found. Matching by name alone never selects anything.
# If the recorded pid is gone but its group still has members (the orphans), those are stopped when the pid file has
# both lines 2 and 3 and one member is still a `prefect <name>` process; a group id cannot be handed to a new group
# while any member, or the leader's pid, is still in use.
#
# Safety (B3): a group is signalled only if its id is > 1 and is not this script's own process group (`kill -- -0`/-1
# and our own group are never used). A pid whose start time differs from the recorded start= line is a reused pid: it
# is reported and nothing is signalled.
#
# PREFECT_DOWN_WAIT is how many seconds to wait for them to exit after SIGTERM (default 10). What is still alive then
# gets SIGKILL, and PREFECT_DOWN_KILL_WAIT seconds (default 3) more; one that is still alive after that is named and
# makes this exit 1 with the pid file kept (a second run tries again).
set -euo pipefail

cd "$(dirname "$0")/.."  # packages/resource-explorer/
STATE_DIR=".prefect-run"
WAIT="${PREFECT_DOWN_WAIT:-10}"
KILL_WAIT="${PREFECT_DOWN_KILL_WAIT:-3}"

_trim() { tr -s ' ' | sed -e 's/^ //' -e 's/ $//'; }
_pgid_of() { ps -o pgid= -p "$1" 2>/dev/null | tr -d ' '; }
_start_of() { ps -o lstart= -p "$1" 2>/dev/null | _trim; }
OWN_PGID="$(_pgid_of $$)"

# $1 and every process below it, deepest first
_tree() {
  local pid="$1" child
  for child in $(pgrep -P "$pid" 2>/dev/null || true); do
    _tree "$child"
  done
  echo "$pid"
}

# running, and not a zombie (a stopped child nobody has reaped yet is gone, though kill -0 still answers for it)
_alive() {
  kill -0 "$1" 2>/dev/null || return 1
  local state
  state="$(ps -o stat= -p "$1" 2>/dev/null | tr -d ' ')"
  [ -n "$state" ] && [ "${state#Z}" = "$state" ]
}

# B3: a group that may be signalled as a group: a number > 1 that is not our own process group
_safe_group() {
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  [ "$1" -gt 1 ] && [ "$1" != "$OWN_PGID" ]
}

# the live members of process group $1
_members() {
  ps -A -o pid= -o pgid= 2>/dev/null | awk -v g="$1" '$2 == g { print $1 }' | while read -r p; do
    _alive "$p" && echo "$p"
  done
  return 0
}

# the groups to stop for the tree $*: each member that leads its own group (pgid == pid), if that group is safe
_led_groups() {
  local p
  for p in "$@"; do
    [ "$(_pgid_of "$p")" = "$p" ] && _safe_group "$p" && echo "$p"
  done
  return 0
}

_signal() {  # $1 = signal; $2 = groups; $3 = pids
  local sig="$1" g p
  for g in $2; do _safe_group "$g" && kill "-$sig" -- "-$g" 2>/dev/null || true; done
  for p in $3; do kill "-$sig" "$p" 2>/dev/null || true; done
}

_left() {  # live pids among $2, plus live members of the groups $1
  local g p
  { for p in $2; do _alive "$p" && echo "$p"; done
    for g in $1; do _members "$g"; done; } | sort -un | tr '\n' ' ' | sed 's/ $//'
}

_wait_gone() {  # $1 = seconds; $2 = groups; $3 = pids
  local waited=0
  while [ "$waited" -lt "$1" ]; do
    [ -z "$(_left "$2" "$3")" ] && return 0
    sleep 1
    waited=$((waited + 1))
  done
  [ -z "$(_left "$2" "$3")" ]
}

_stop() {
  local name="$1"
  local pidfile="$STATE_DIR/$name.pid"
  local pid="" rec_pgid="" rec_start=""
  if [ -f "$pidfile" ]; then
    pid="$(sed -n 1p "$pidfile" | tr -d ' ')"
    rec_pgid="$(sed -n 's/^pgid=//p' "$pidfile" | tr -d ' ')"
    rec_start="$(sed -n 's/^start=//p' "$pidfile" | _trim)"
  fi
  case "$pid" in *[!0-9]*|0|1) pid="" ;; esac       # B3: never pid/group 0 or 1

  local groups="" pids="" what=""
  if [ -n "$pid" ] && _alive "$pid"; then
    # B3: the recorded start time must still be this pid's; otherwise the pid was reused and is someone else's
    if [ -n "$rec_start" ] && [ "$(_start_of "$pid")" != "$rec_start" ]; then
      echo "- pid $pid was reused by another process (start time differs from the pid file); not touching it"
      rm -f "$pidfile"
      return 0
    fi
    # W-68-1: after a reboot or crash the pid file survives and its pid can belong to ANY process by now. Only a process
    # whose command line says it is the Prefect $name that prefect_up.sh started (`... prefect worker ...` / `... prefect
    # server start`, also the `uv run` wrapper line) is touched; anything else, and its children, are left alone.
    local args
    args="$(ps -o args= -p "$pid" 2>/dev/null || true)"
    case "$args" in
      *"prefect $name"*) ;;
      *)
        echo "- pid $pid is not a Prefect process (stale pid file); not touching it"
        rm -f "$pidfile"
        return 0
        ;;
    esac
    pids="$(_tree "$pid")"
    # shellcheck disable=SC2086
    groups="$(_led_groups $pids)"
    what="pid $pid"
  elif [ -n "$pid" ] && [ -n "$rec_pgid" ] && [ -n "$rec_start" ] && [ "$rec_pgid" = "$pid" ] && _safe_group "$rec_pgid" \
       && [ -n "$(_members "$rec_pgid")" ]; then
    # TR-140: the leader is gone; its group's surviving members are its orphans. Touched only if one is still Prefect.
    local m found=""
    for m in $(_members "$rec_pgid"); do
      case "$(ps -o args= -p "$m" 2>/dev/null || true)" in *"prefect $name"*) found=1 ;; esac
    done
    if [ -z "$found" ]; then
      echo "- pid $pid is gone and its process group $rec_pgid holds no Prefect $name process; not touching it"
      rm -f "$pidfile"
      return 0
    fi
    groups="$rec_pgid"
    what="orphaned process group $rec_pgid of pid $pid"
  else
    echo "- $name not running (or not started by prefect_up.sh)"
    rm -f "$pidfile"
    return 0
  fi

  local all
  all="$(_left "$groups" "$pids")"
  _signal TERM "$groups" "$pids"
  if _wait_gone "$WAIT" "$groups" "$pids"; then
    local n
    n="$(echo $all | wc -w | tr -d ' ')"
    echo "✓ Stopped $name ($what$( [ "$n" -gt 1 ] && echo " and $((n - 1)) other process(es)" ))"
    rm -f "$pidfile"
    return 0
  fi
  local left
  left="$(_left "$groups" "$pids")"
  echo "- $name still running ${WAIT}s after SIGTERM (pid $left); sending SIGKILL"
  _signal KILL "$groups" "$left"
  if _wait_gone "$KILL_WAIT" "$groups" "$left"; then
    echo "✓ Stopped $name ($what, after SIGKILL)"
    rm -f "$pidfile"
    return 0
  fi
  left="$(_left "$groups" "$left")"
  echo "✗ $name did not stop even after SIGKILL: still running (pid $left). Investigate it by hand, then re-run."
  return 1
}

failed=0
_stop worker || failed=1
_stop server || failed=1
exit "$failed"
