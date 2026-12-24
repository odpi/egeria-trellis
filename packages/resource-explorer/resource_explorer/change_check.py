"""Check for changes: ask a resource's source one cheap question and compare the answer with what RE holds.

One interface, several callers (BRIEF-RE-CHANGE-CHECK, Addendum 1): the API (`/api/v1/change-checks`), the CLI
(`resource-explorer check-changes`), and later the button and the scheduler all call `run_check`. It never re-surveys
or re-imports: acting on the answer is the caller's choice.

**The answer.** Every check gives the same shape, whoever asked:
`{id, kind, slug, result, compared, level, method, details, basis, checked_at, actor}`. `result` is one of three:

- ``changed``: what changed is in `details` ("head moved from a1b2c3d to c3d4e5f");
- ``unchanged_at_level``: nothing differed at the level checked, and `level` says which ("the top two folder levels").
  A partial check never says plain "unchanged";
- ``could_not_tell``: why ("source unreachable", "this forge is not read"). Never shown as unchanged.

**How, per kind.** The caller may narrow a method's bound but never exceed the administrator's (`bounds()`); a request
past a bound is refused, never quietly clamped. The result states the method and the bound it used.

- ``repo``: one counted GitHub request for the branch's head (`/repos/{o}/{r}/branches/{b}`), compared with the commit
  of the newest survey of that branch (`repo_branch_runs`). GitHub only.
- ``open_data``: CKAN only. ``portal-date`` is one `package_show`, compared with the publisher record RE holds (the
  dataset's modified date and each resource's own dates, URL and size). ``resource-headers`` is a bounded HEAD of each
  resource's URL (ETag, Last-Modified, Content-Length), compared with the headers an earlier check kept.
- ``database``: ``structure`` reads the tables and columns of the schemas the last survey read, compared with the
  stored inventory; ``statistics`` reads each table's insert/update/delete counters, compared with the newest stored
  activity snapshot.
- ``filesystem``: the files directly in the top folder and (depth 2) in each first-level folder, by path, size and
  modified time, compared with the newest stored walk; deeper changes are not seen, and the level says so. Bounded by
  the number of entries listed.

**Where it is kept.** One `step_runs` row per check (`step_key` "change_check", `entity_type` the kind, `executor_ref`
the check's id, `metrics` the answer): no table is added. A "changed" answer also writes a decision row (kind
"change_check", action "flag"), so the trace shows what was noticed and by whom, and every check writes an Activity row.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

STEP_KEY = "change_check"
#: What a person sees this called: the card's press, the schedule and the Activity row.
DISPLAY_NAME = "Check for changes"
#: Who a timer-run check is attributed to: the schedule, never the person who set it (their id is in `set_by`).
SCHEDULE_ACTOR = "schedule"
#: A subscription hears once when a scheduled check could not tell this many times in a row.
COULD_NOT_TELL_TIMES_ENV, DEFAULT_COULD_NOT_TELL_TIMES = "RE_CHANGE_CHECK_COULD_NOT_TELL_TIMES", 3
CHANGED, UNCHANGED, COULD_NOT_TELL = "changed", "unchanged_at_level", "could_not_tell"
RESULTS = (CHANGED, UNCHANGED, COULD_NOT_TELL)
#: CLI exit codes: a script can never read "could not tell" as "unchanged". Any other non-zero is a failed call.
EXIT_CODES = {UNCHANGED: 0, CHANGED: 10, COULD_NOT_TELL: 20}

KINDS = ("repo", "open_data", "database", "filesystem")
ALIASES = {"repository": "repo", "repositories": "repo", "repos": "repo", "dataset": "open_data", "open-data": "open_data",
           "databases": "database", "db": "database", "file_system": "filesystem", "file-system": "filesystem", "filesystems": "filesystem"}
#: Each kind's methods, the first being the default.
METHODS = {"repo": ("branch-head",), "open_data": ("portal-date", "resource-headers"),
           "database": ("structure", "statistics"), "filesystem": ("top-levels",)}

#: The administrator's bounds (host settings). A caller may ask for less, never more.
FS_MAX_DEPTH_ENV, FS_MAX_ENTRIES_ENV, HEADERS_MAX_ENV = ("RE_CHANGE_CHECK_FS_MAX_DEPTH", "RE_CHANGE_CHECK_FS_MAX_ENTRIES",
                                                         "RE_CHANGE_CHECK_MAX_HEADERS")
DEFAULT_FS_MAX_DEPTH, DEFAULT_FS_MAX_ENTRIES, DEFAULT_HEADERS_MAX = 2, 20000, 10
HEAD_TIMEOUT_SECONDS = 10


class CheckRefused(Exception):
    """A request the interface will not run: `status` is the HTTP status, the message the words."""

    def __init__(self, status: int, words: str):
        super().__init__(words)
        self.status = status
        self.words = words


@dataclass
class Answer:
    result: str
    compared: str
    level: str = ""
    details: list[str] = field(default_factory=list)
    basis: str = ""
    #: resource-headers only: the headers read, kept for the next check to compare with.
    headers: dict | None = None


def _now() -> str:
    """To the microsecond, as a survey's own time is kept: which of the two came first decides whether a change stands."""
    return datetime.now(UTC).isoformat()


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def bounds() -> dict:
    """The administrator's bounds, read on every call."""
    return {"filesystem_depth": min(2, _int_env(FS_MAX_DEPTH_ENV, DEFAULT_FS_MAX_DEPTH)),
            "filesystem_entries": _int_env(FS_MAX_ENTRIES_ENV, DEFAULT_FS_MAX_ENTRIES),
            "open_data_headers": _int_env(HEADERS_MAX_ENV, DEFAULT_HEADERS_MAX)}


def normalise_kind(kind: str) -> str:
    k = (kind or "").strip().lower()
    k = ALIASES.get(k, k)
    if k not in KINDS:
        raise CheckRefused(422, f"'{kind}' is not a kind Check for changes reads: {', '.join(KINDS)}")
    return k


def options_for(kind: str, options: dict | None) -> dict:
    """The caller's options, checked against the bounds: `{method, depth | branch | max_headers}`. Refused, never
    clamped, past a bound or for an option the kind does not take."""
    opts = dict(options or {})
    method = str(opts.pop("method", "") or METHODS[kind][0])
    if method not in METHODS[kind]:
        raise CheckRefused(422, f"'{method}' is not a method for a {kind}: {', '.join(METHODS[kind])}")
    out = {"method": method}
    b = bounds()
    if kind == "filesystem":
        depth = opts.pop("depth", b["filesystem_depth"])
        try:
            depth = int(depth)
        except (TypeError, ValueError):
            raise CheckRefused(422, "depth is a whole number of folder levels (1 or 2)") from None
        if depth < 1 or depth > b["filesystem_depth"]:
            raise CheckRefused(422, f"depth {depth} is past the bound: 1 to {b['filesystem_depth']} folder levels "
                                    f"(set by {FS_MAX_DEPTH_ENV})")
        out["depth"] = depth
    elif kind == "repo":
        out["branch"] = str(opts.pop("branch", "") or "").strip()
    elif kind == "open_data" and method == "resource-headers":
        n = opts.pop("max_headers", b["open_data_headers"])
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise CheckRefused(422, "max_headers is a whole number of resources") from None
        if n < 1 or n > b["open_data_headers"]:
            raise CheckRefused(422, f"max_headers {n} is past the bound: 1 to {b['open_data_headers']} resources "
                                    f"(set by {HEADERS_MAX_ENV})")
        out["max_headers"] = n
    if opts:
        raise CheckRefused(422, f"not an option for a {kind}: {', '.join(sorted(opts))}")
    return out


# ── one check at a time per resource ────────────────────────────────────────────────────────────────────────────────
# In this process by a lock; across processes by the run queue (a queued or running batch check of the same resource).
# Two single checks started in two different processes at the same instant are not stopped: each is a cheap read, and
# each keeps its own answer.

_running: set[tuple[str, str]] = set()
_running_lock = threading.Lock()
ALREADY_CHECKING = "already checking: a check of this resource is running; its answer will be here when it ends"


def in_flight(registry, kind: str, slug: str, *, but: str = "") -> str:
    """The id of a queued or running batch check of this resource (another process may be running it), '' when none.
    `but` leaves out the asking check's own row."""
    import json

    with registry._conn() as conn:
        rows = conn.execute("SELECT id, target FROM runs WHERE kind = 'change_check_run' AND state IN "
                            "('queued', 'claimed', 'running')").fetchall()
    for r in rows:
        try:
            t = json.loads(r["target"] or "{}")
        except ValueError:
            continue
        if r["id"] != but and t.get("kind") == kind and t.get("slug") == slug:
            return r["id"]
    return ""


def _claim(kind: str, slug: str) -> bool:
    with _running_lock:
        if (kind, slug) in _running:
            return False
        _running.add((kind, slug))
        return True


def _release(kind: str, slug: str) -> None:
    with _running_lock:
        _running.discard((kind, slug))


# ── the interface ───────────────────────────────────────────────────────────────────────────────────────────────────

def run_check(registry, kind: str, slug: str, options: dict | None = None, *, actor: str = "", transport=None,
              github=None, check_id: str = "", batch_id: str = "", set_by: str = "") -> dict:
    """Ask, compare, keep and answer. The same code path for every caller. Raises CheckRefused (404 no such resource,
    409 already checking, 422 a bad option)."""
    kind = normalise_kind(kind)
    opts = options_for(kind, options)
    slug, name = _resolve(registry, kind, slug)
    if in_flight(registry, kind, slug, but=check_id) or not _claim(kind, slug):
        raise CheckRefused(409, ALREADY_CHECKING)
    try:
        try:
            answer = _CHECKS[kind](registry, slug, opts, transport=transport, github=github)
        except CheckRefused:
            raise
        except Exception as exc:  # noqa: BLE001 -- a check that fails says why; it is never read as unchanged
            log.warning("change check %s %s failed: %s", kind, slug, type(exc).__name__)
            answer = Answer(COULD_NOT_TELL, "nothing compared", details=[f"the check failed: {_short(exc)}"])
        fields = {k: v for k, v in asdict(answer).items() if not (k == "headers" and v is None)}
        out = {"id": check_id or str(uuid.uuid4()), "kind": kind, "slug": slug, **fields,
               "method": opts["method"], "options": opts, "checked_at": _now(), "actor": actor}
        if batch_id:
            out["batch_id"] = batch_id
        if set_by:
            out["set_by"] = set_by
        _keep(registry, out, name)
        return out
    finally:
        _release(kind, slug)


def get_check(registry, check_id: str) -> dict | None:
    with registry._conn() as conn:
        r = conn.execute("SELECT metrics FROM step_runs WHERE step_key = ? AND executor_ref = ?",
                         (STEP_KEY, check_id)).fetchone()
    return _decode(r) if r else None


def history(registry, kind: str, slug: str, limit: int = 50, result: str = "") -> list[dict]:
    """The checks kept for a resource, newest first; `result` keeps only those that answered it."""
    kind = normalise_kind(kind)
    try:
        slug = _resolve(registry, kind, slug)[0]
    except CheckRefused:
        pass                                    # gone from the registry: its checks are still read by the slug given
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type=kind, limit=limit,
                                    metrics_like=f'%"result": "{result}"%' if result else None)
    return [r.get("metrics") or {} for r in rows]


def summary_words(answer: dict) -> str:
    """One line: "changed: head moved from a1b2c3d to c3d4e5f", "unchanged at the top two folder levels", ..."""
    if answer["result"] == CHANGED:
        return "changed: " + "; ".join(answer.get("details") or [answer.get("compared", "")])
    if answer["result"] == UNCHANGED:
        return f"unchanged at {answer.get('level') or 'the level checked'}"
    return "could not tell: " + "; ".join(answer.get("details") or ["no reason recorded"])


def _decode(r) -> dict:
    import json

    raw = r["metrics"] if hasattr(r, "keys") else r[0]
    try:
        return json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return {}


def _short(exc: Exception, limit: int = 200) -> str:
    return (str(exc) or exc.__class__.__name__).splitlines()[0][:limit]


def _keep(registry, out: dict, name: str) -> None:
    """The step_runs row, the Activity row, and on "changed" the decision row."""
    from resource_explorer import activity_logger
    from resource_explorer import decision_log as dl

    out["activity_id"] = activity_logger.log_press(
        registry, out["kind"], out["slug"], name, what=DISPLAY_NAME, outcome=summary_words(out), by=_by_words(out),
        status="ok" if out["result"] != COULD_NOT_TELL else "partial",
        detail={"check_id": out["id"], "result": out["result"], "method": out["method"]})
    registry.record_step_run(out["slug"], STEP_KEY, out["checked_at"], entity_type=out["kind"],
                             source="resource-explorer", executor="local", executor_ref=out["id"], metrics=out)
    if out["result"] == CHANGED:
        with dl.decision(registry, "change_check", "flag", entity_type=out["kind"], entity_slug=out["slug"],
                         actor=out["actor"], offer={"check_id": out["id"], "method": out["method"]},
                         choice={"result": CHANGED, "compared": out["compared"][:dl.MAX_VALUE_CHARS],
                                 "by": _by_words(out) or dl.SERVICE_ACTOR}):
            pass


def _by_words(out: dict) -> str:
    """"alice", or "schedule (set by alice)" for a timer-run check."""
    return f"{out['actor']} (set by {out['set_by']})" if out.get("set_by") else out["actor"]


# ── what the Start card and a subscription read ─────────────────────────────────────────────────────────────────────

def _brief(a: dict) -> dict:
    return {"id": a.get("id"), "result": a.get("result"), "words": summary_words(a), "checked_at": a.get("checked_at"),
            "by": _by_words(a) if a.get("actor") else ""}


def notice(registry, kind: str, slug: str, since=None) -> dict:
    """What the checks say now: `{"latest": brief | None, "changed": brief | None}`, `latest` being the newest check since
    the last survey or import (`since`).

    "Changed" stands until the record it was compared with is renewed (`held_at`), or a check of the SAME method and
    options says unchanged. A survey that did not renew that record (a repository's Scouting scan reads no code) does not
    clear it. "Could not tell" never clears it, and neither does a different or shallower method (an unchanged structure
    says nothing about the rows).

    A card asks this on every load, so the newest check is read alone, and the rest only where one of them says changed."""
    from resource_explorer.start_summary import parse_time

    start = parse_time(since)

    def after(a: dict, moment) -> bool:
        at = parse_time(a.get("checked_at"))
        return at is not None and at >= moment

    rows = [a for a in history(registry, kind, slug, limit=1) if start is None or after(a, start)]
    every = (history(registry, kind, slug, limit=200)
             if history(registry, kind, slug, limit=1, result=CHANGED) else [])
    changed, decided = None, set()
    for a in every:                             # newest first
        key = (a.get("method"), repr(sorted((a.get("options") or {}).items())))
        if a.get("result") == COULD_NOT_TELL or key in decided:
            continue
        decided.add(key)
        if a.get("result") == CHANGED and changed is None and (
                start is None or after(a, parse_time(held_at(registry, kind, slug, str(a.get("method") or ""))) or start)):
            changed = a
    return {"latest": _brief(rows[0]) if rows else None, "changed": _brief(changed) if changed else None}


def held_at(registry, kind: str, slug: str, method: str = "") -> str:
    """When the record a check of this method compares with was stored: the newest commit a survey read (a survey reads
    the default branch, so an older branch has its own record only where the default was renamed), the newest walk,
    the newest inventory or activity snapshot. "" when the last survey or import is what renews it (open data), when
    nothing is stored, or when Egeria has surveyed the file system since RE's newest walk: that survey stores no walk, so
    it, not the old walk, is what a change is judged from (and a new check says could not tell). A walk RE measured
    beside Egeria's survey is a walk like any other."""
    kind = normalise_kind(kind)
    if kind == "repo":
        held = _surveyed_branches(registry, slug)
        return str(held[0].get("recorded_at") or "") if held else ""
    if kind == "filesystem":
        runs = registry.list_filesystem_walk_runs(slug)
        walk = str(runs[0].get("run_id") or "") if runs else ""
        return "" if _egeria_surveyed_since(registry, slug, walk) else walk
    if kind == "database":
        if method == "statistics":
            rows = registry.query_detail_rows("database_table_activity", slug)
            return max((str(r.get("surveyed_at") or "") for r in rows), default="")
        from resource_explorer import quality_batch

        keys = quality_batch._inventory_keys(registry, slug)
        return str(keys[0][0] or "") if keys else ""
    return ""


def scheduled_news(registry, kind: str, slug: str) -> tuple[str, str]:
    """What the newest SCHEDULED check has to tell a subscriber, as (headline, words), or ("", "") when nothing is new.

    - "changed": once per difference. The same difference found again the next day is not news; a further move is, and
      so is one found after a re-survey (the basis it was compared with is then another).
    - "could not tell": once, when it reaches N checks in a row, so a source that went away is not silent."""
    rows = [a for a in history(registry, kind, slug, limit=200) if a.get("actor") == SCHEDULE_ACTOR]
    if not rows:
        return "", ""
    newest = rows[0]
    if newest["result"] == CHANGED:
        same = lambda a: (a.get("method"), a.get("basis"), a.get("details"))
        for a in rows[1:]:
            if a["result"] == COULD_NOT_TELL:
                continue
            if a["result"] == CHANGED and same(a) == same(newest):
                return "", ""
            break
        return "changed at the source", summary_words(newest)
    if newest["result"] == COULD_NOT_TELL:
        n = 0
        for a in rows:
            if a["result"] != COULD_NOT_TELL:
                break
            n += 1
        if n == _int_env(COULD_NOT_TELL_TIMES_ENV, DEFAULT_COULD_NOT_TELL_TIMES):
            return f"could not tell {n} times in a row", summary_words(newest)
    return "", ""


def _resolve(registry, kind: str, slug: str) -> tuple[str, str]:
    """(the registered slug, the display name). The registry accepts a slug spelled with '-' or '_'; a check is kept
    under the one it holds, so every caller finds the same history."""
    if kind == "repo":
        p = registry.get(slug)
        if p is None:
            raise CheckRefused(404, f"no repository '{slug}' is registered")
        return p.slug, getattr(p, "display_name", "") or p.slug
    if kind == "database":
        d = registry.get_database(slug, allow_unreadable=True)
        if d is None:
            raise CheckRefused(404, f"no database '{slug}' is registered")
        return d.slug, getattr(d, "display_name", "") or d.slug
    if kind == "filesystem":
        f = registry.get_filesystem(slug)
        if f is None:
            raise CheckRefused(404, f"no file system '{slug}' is registered")
        return f.slug, getattr(f, "display_name", "") or f.slug
    from resource_explorer.open_data.store import OpenDataStore

    ds = OpenDataStore(registry).get_dataset(slug)
    if ds is None:
        raise CheckRefused(404, f"no open data '{slug}' is registered")
    return ds["slug"], str(ds.get("title") or ds["slug"])


# ── repositories ────────────────────────────────────────────────────────────────────────────────────────────────────

def _check_repo(registry, slug: str, opts: dict, *, github=None, **_) -> Answer:
    from resource_explorer.github.client import GitHubClient

    project = registry.get(slug)
    url = str(getattr(project, "github_url", "") or "")
    if "github.com/" not in url:
        return Answer(COULD_NOT_TELL, "nothing compared", details=["this forge is not read (GitHub only)"])
    owner_name = GitHubClient._url_to_slug(url)
    surveyed = _surveyed_branches(registry, slug)
    branch = opts["branch"] or (surveyed[0]["ref_name"] if surveyed else "")
    if not branch:
        return Answer(COULD_NOT_TELL, "nothing compared", details=["no branch of this repository was ever surveyed"])
    held = next((r for r in surveyed if r["ref_name"] == branch), None)
    if held is None or not held.get("surveyed_commit"):
        return Answer(COULD_NOT_TELL, f"branch {branch}: nothing compared",
                      details=[f"branch {branch} was never surveyed, so there is no commit to compare with"])
    spent = _github_spent.get("until")
    if isinstance(spent, float) and spent > datetime.now(UTC).timestamp():
        return Answer(COULD_NOT_TELL, f"branch {branch}: nothing compared", details=[str(_github_spent["words"])])
    client = github or GitHubClient()
    try:
        _headers, body = client.rest_get(f"/repos/{owner_name}/{branch_path(branch)}")
    except Exception as exc:  # noqa: BLE001 -- said as could not tell, with the reset time for a rate limit
        return Answer(COULD_NOT_TELL, f"branch {branch}: nothing compared", details=[_github_words(exc)])
    head = str(((body or {}).get("commit") or {}).get("sha") or "")
    if not head:
        return Answer(COULD_NOT_TELL, f"branch {branch}: nothing compared", details=["GitHub gave no head commit"])
    was = held["surveyed_commit"]
    basis = f"the commit the survey of {held.get('recorded_at', '')[:16]} read on branch {branch}"
    if head != was:
        return Answer(CHANGED, f"branch {branch}: head {head[:7]}, last surveyed {was[:7]}",
                      level="the branch head", details=[f"head moved from {was[:7]} to {head[:7]}"], basis=basis)
    return Answer(UNCHANGED, f"branch {branch}: head {head[:7]}, last surveyed {was[:7]}",
                  level=f"the head of branch {branch} (exact)", basis=basis)


def branch_path(branch: str) -> str:
    from urllib.parse import quote

    return "branches/" + quote(branch, safe="")


def _surveyed_branches(registry, slug: str) -> list[dict]:
    """The surveyed branch refs of a repository, newest run first."""
    with registry._conn() as conn:
        rows = conn.execute("SELECT ref_name, surveyed_commit, recorded_at FROM repo_branch_runs WHERE slug = ? AND "
                            "tier = 'surveyed' AND ref_kind = 'branch' ORDER BY recorded_at DESC, run_id DESC",
                            (registry._normalize_slug(slug),)).fetchall()
    out, seen = [], set()
    for r in rows:
        d = dict(r)
        if d["ref_name"] not in seen:
            seen.add(d["ref_name"])
            out.append(d)
    return out


def _github_words(exc: Exception) -> str:
    status = getattr(exc, "status", None)
    headers = getattr(exc, "headers", None) or {}
    if status == 403 and str(headers.get("x-ratelimit-remaining", "")) == "0":
        reset = headers.get("x-ratelimit-reset")
        when = datetime.fromtimestamp(int(reset), UTC).isoformat(timespec="minutes") if str(reset or "").isdigit() else "later"
        words = f"GitHub's rate limit is spent; it resets at {when}"
        if str(reset or "").isdigit():
            _github_spent.update(words=words, until=float(int(reset)))
        return words
    if status == 404:
        return "GitHub does not know this repository or branch (or this token cannot see it)"
    return f"GitHub could not be read: {_short(exc)}"


# ── open data (CKAN) ────────────────────────────────────────────────────────────────────────────────────────────────

#: Each resource's fields compared on portal-date.
RESOURCE_FIELDS = ("last_modified", "metadata_modified", "url", "size")


def _check_open_data(registry, slug: str, opts: dict, *, transport=None, **_) -> Answer:
    from resource_explorer.open_data.store import OpenDataStore

    store = OpenDataStore(registry)
    ds = store.get_dataset(slug)
    portal = store.get_portal(ds["portals"][0]) if ds.get("portals") else None
    if portal is None:
        return Answer(COULD_NOT_TELL, "nothing compared", details=["its portal is no longer registered"])
    if str(portal.get("api_kind") or "").strip().lower() not in ("ckan", "ckan api", "ckan api 3"):
        return Answer(COULD_NOT_TELL, "nothing compared", details=["method not available for this portal (CKAN only)"])
    if transport is None:
        from resource_explorer.open_data.transport import HttpTransport
        transport = HttpTransport()
    if opts["method"] == "resource-headers":
        return _headers_check(registry, slug, ds, opts, transport)
    from resource_explorer.open_data.refresh import _dataset_id
    from resource_explorer.open_data.service import portal_adapter

    try:
        row = portal_adapter(portal, transport).describe(_dataset_id(ds))     # one package_show
    except Exception as exc:  # noqa: BLE001
        return Answer(COULD_NOT_TELL, "nothing compared", details=[f"source unreachable: {_short(exc)}"])
    now_rec, held = row.get("record") or {}, ds.get("record") or {}
    basis = f"the publisher record RE holds, as read at {str(ds.get('retrieved_at') or '')[:16]}"
    now_mod, held_mod = now_rec.get("metadata_modified"), held.get("metadata_modified")
    if not now_mod:
        return Answer(COULD_NOT_TELL, "nothing compared", details=["the portal gives no modified date"], basis=basis)
    details = []
    if held_mod and now_mod != held_mod:
        details.append(f"the dataset's modified date moved from {held_mod} to {now_mod}")
    before = {str(r.get("id") or r.get("name")): r for r in held.get("resources") or [] if isinstance(r, dict)}
    after = {str(r.get("id") or r.get("name")): r for r in now_rec.get("resources") or [] if isinstance(r, dict)}
    for key in sorted(after.keys() - before.keys()):
        details.append(f"resource added: {after[key].get('name') or key}")
    for key in sorted(before.keys() - after.keys()):
        details.append(f"resource removed: {before[key].get('name') or key}")
    for key in sorted(before.keys() & after.keys()):
        for f in RESOURCE_FIELDS:
            if before[key].get(f) and str(before[key].get(f)) != str(after[key].get(f)):
                details.append(f"resource {after[key].get('name') or key}: {f} {before[key].get(f)} → {after[key].get(f)}")
    compared = f"the dataset's modified date and {len(after)} resource(s)"
    if not held_mod:
        details_unknown = ["RE holds no modified date from the import to compare with"]
        return Answer(CHANGED if details else COULD_NOT_TELL, compared, details=details or details_unknown, basis=basis)
    if details:
        return Answer(CHANGED, compared, level="the portal's record", details=details, basis=basis)
    return Answer(UNCHANGED, compared, level="the portal's record (dates, URLs and sizes as the portal states them)",
                  basis=basis)


def _headers_check(registry, slug: str, ds: dict, opts: dict, transport) -> Answer:
    """HEAD each resource URL (bounded); compare with the headers the earliest header check since RE's last read kept."""
    urls = [(str(r.get("id") or r.get("name")), str(r.get("url") or ""))
            for r in (ds.get("record") or {}).get("resources") or [] if isinstance(r, dict) and r.get("url")]
    if not urls:
        return Answer(COULD_NOT_TELL, "nothing compared", details=["the dataset lists no resource URL"])
    shown = urls[: opts["max_headers"]]
    seen, unread = {}, []
    for key, url in shown:
        got = head(transport, url)
        if isinstance(got, str):
            unread.append(f"{key}: {got}")
        else:
            seen[key] = got
    bound = f"{len(shown)} of {len(urls)} resource(s), at most {opts['max_headers']}"
    if not seen:
        return Answer(COULD_NOT_TELL, f"headers of {bound}", details=unread or ["no headers given"])
    earlier = _earlier_headers(registry, slug, str(ds.get("retrieved_at") or ""))
    based = [k for k in seen if earlier.get(k)]
    if not based:
        # Nothing to compare (a first look, a different max_headers, or an earlier look that could not read them):
        # never unchanged. These headers are kept, so the next check has a baseline.
        return Answer(COULD_NOT_TELL, f"headers of {bound}, none compared", basis="none yet", headers=seen,
                      details=["no earlier headers to compare: these are kept for the next check"] + unread)
    details = []
    for key in based:
        was, now = earlier[key], seen[key]
        for h in ("etag", "last_modified", "content_length"):
            if was.get(h) and now.get(h) and was[h] != now[h]:
                details.append(f"resource {key}: {h.replace('_', '-')} {was[h]} → {now[h]}")
    counted = f"{len(based)} of {len(shown)} compared"
    compared = f"headers of {bound}, {counted}"
    basis = "the headers the first header check after RE's last read kept, per resource"
    no_baseline = len(seen) - len(based)
    level = f"the headers of {counted}" + "".join(
        f"; {n} {words}" for n, words in ((no_baseline, "had no earlier headers"), (len(unread), "not read")) if n)
    if details:
        return Answer(CHANGED, compared, level="the files' headers", details=details, basis=basis, headers=seen)
    return Answer(UNCHANGED, compared, level=level, details=unread, basis=basis, headers=seen)


def head(transport, url: str) -> dict | str:
    """A bounded HEAD: `{etag, last_modified, content_length}`, or the words why not (a 405, no headers, unreachable)."""
    do = getattr(transport, "head", None)
    if do is None:
        return "this transport cannot ask for headers"
    try:
        status, headers = do(url, timeout=HEAD_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        return f"unreachable: {_short(exc, 120)}"
    if status == 405:
        return "the server does not answer HEAD (405)"
    if status >= 400:
        return f"the server answered {status}"
    low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    out = {"etag": low.get("etag", ""), "last_modified": low.get("last-modified", ""),
           "content_length": low.get("content-length", "")}
    if not any(out.values()):
        return "no ETag, Last-Modified or Content-Length given"
    return out


def _earlier_headers(registry, slug: str, since: str) -> dict:
    """Per resource, the headers the FIRST check since RE's last read kept for it: {resource: headers}. A resource
    first read by a later check gets its baseline from that check; a baseline is never moved on by a later one. Every
    check since that read is looked at (no count bound)."""
    with registry._conn() as conn:
        rows = conn.execute("SELECT metrics FROM step_runs WHERE slug = ? AND step_key = ? AND entity_type = ? AND "
                            "surveyed_at >= ? ORDER BY surveyed_at, id", (slug, STEP_KEY, "open_data", since)).fetchall()
    out: dict = {}
    for r in rows:
        for key, h in (_decode(r).get("headers") or {}).items():
            out.setdefault(key, h)
    return out


# ── databases ───────────────────────────────────────────────────────────────────────────────────────────────────────

STRUCTURE_SQL = ("SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns "
                 "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2, 3")
COUNTERS_SQL = ("SELECT schemaname, relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables "
                "ORDER BY 1, 2")


def _check_database(registry, slug: str, opts: dict, **_) -> Answer:
    from resource_explorer.credential_handoff import resolve_credentials
    from resource_explorer.surveyors.database.connection import database_connection

    db = registry.get_database(slug, allow_unreadable=True)
    from resource_explorer.native_survey_run import _is_postgres

    if not _is_postgres(db):                                    # the one list of Postgres spellings RE stores
        return Answer(COULD_NOT_TELL, "nothing compared",
                      details=[f"method not available for this database type ({getattr(db, 'db_type', '') or 'not stated'})"])
    if db.db_type != "postgresql":                              # database_connection names the one spelling
        import dataclasses

        db = dataclasses.replace(db, db_type="postgresql")
    user, password = resolve_credentials(db)
    held = _held_structure(registry, slug, user) if opts["method"] == "structure" else _held_counters(registry, slug)
    if held == OTHER_LOGIN:
        return Answer(COULD_NOT_TELL, "nothing compared",
                      details=["every stored inventory was made with a different login from the one saved for this database, "
                               "and different logins can see different things"])
    if held is None:
        what = "inventory" if opts["method"] == "structure" else "activity snapshot"
        return Answer(COULD_NOT_TELL, "nothing compared", details=[f"no stored {what} to compare with"])
    try:
        with database_connection(db, {"user": user, "password": password}, connect_timeout=10) as conn:
            rows = conn.execute_query(STRUCTURE_SQL if opts["method"] == "structure" else COUNTERS_SQL)
    except Exception as exc:  # noqa: BLE001 -- the text of a driver error can quote a value: the class only
        return Answer(COULD_NOT_TELL, "nothing compared",
                      details=[f"source unreachable: could not read the database ({type(exc).__name__})"])
    if opts["method"] == "structure":
        return _compare_structure(held, rows)
    return _compare_counters(held, rows)


#: `_held_structure`'s answer when inventories are stored, but none this check's login could be compared with.
OTHER_LOGIN = "other login"


def _held_structure(registry, slug: str, login: str) -> dict | str | None:
    """{(schema, table, column): data_type} of the newest stored inventory made with `login`, the one this check reads with,
    with its time; None when none is stored. An inventory whose login was not recorded counts: Egeria's own surveys and RE's
    older ones used the saved login."""
    from resource_explorer import quality_batch
    from resource_explorer.survey_logins import logins

    invs = quality_batch.inventories(registry, slug)
    if not invs:
        return None
    made_with = logins(registry, slug)
    inv = next((i for i in invs if made_with.get((i.surveyed_at, i.source), "") in ("", login)), None)
    if inv is None:
        return OTHER_LOGIN
    cols = registry.query_detail_rows("database_columns", slug, inv.surveyed_at, inv.source)
    return {"at": inv.surveyed_at, "tables": set(inv.tables),
            "columns": {(c.get("schema_name") or "", c.get("table_name") or "", c.get("column_name") or ""):
                        (c.get("data_type") or "").strip() for c in cols}}


def _compare_structure(held: dict, rows: list[dict]) -> Answer:
    schemas = {s for s, _ in held["tables"]}
    live_cols = {(r["table_schema"], r["table_name"], r["column_name"]): str(r.get("data_type") or "").strip()
                 for r in rows if r.get("table_schema") in schemas}
    live_tables = {(s, t) for s, t, _ in live_cols}
    details = []
    added, dropped = sorted(live_tables - held["tables"]), sorted(held["tables"] - live_tables)
    if added:
        details.append(f"{len(added)} table(s) added: " + ", ".join(f"{s}.{t}" for s, t in added[:5]))
    if dropped:
        details.append(f"{len(dropped)} table(s) dropped: " + ", ".join(f"{s}.{t}" for s, t in dropped[:5]))
    same = held["tables"] & live_tables
    c_added = [k for k in live_cols.keys() - held["columns"].keys() if k[:2] in same]
    c_dropped = [k for k in held["columns"].keys() - live_cols.keys() if k[:2] in same]
    retyped = [k for k in held["columns"].keys() & live_cols.keys() if held["columns"][k] and held["columns"][k] != live_cols[k]]
    for n, words in ((c_added, "column(s) added"), (c_dropped, "column(s) dropped"), (retyped, "column(s) retyped")):
        if n:
            details.append(f"{len(n)} {words}")
    compared = f"{len(live_tables)} table(s) and {len(live_cols)} column(s) in {len(schemas)} schema(s)"
    basis = f"the inventory the survey of {held['at'][:16]} stored"
    level = f"tables, columns and column types in the {len(schemas)} schema(s) the last survey read"
    if details:
        return Answer(CHANGED, compared, level=level, details=details, basis=basis)
    return Answer(UNCHANGED, compared, level=level + "; changes to the data are not seen by this method", basis=basis)


def _held_counters(registry, slug: str) -> dict | None:
    rows = registry.query_detail_rows("database_table_activity", slug)
    if not rows:
        return None
    at = max(str(r.get("surveyed_at") or "") for r in rows)
    newest = [r for r in rows if str(r.get("surveyed_at") or "") == at]
    return {"at": at, "tables": {(r.get("schema_name") or "", r.get("table_name") or ""):
                                 (r.get("rows_inserted"), r.get("rows_updated"), r.get("rows_deleted")) for r in newest}}


def _compare_counters(held: dict, rows: list[dict]) -> Answer:
    live = {(r["schemaname"], r["relname"]): (r.get("n_tup_ins"), r.get("n_tup_upd"), r.get("n_tup_del")) for r in rows}
    moved, reset, unknown = [], [], []
    for t, was in held["tables"].items():
        now = live.get(t)
        if now is None or None in was or None in now:
            unknown.append(t)
        elif any(n < w for n, w in zip(now, was, strict=True)):
            reset.append(t)
        elif now != was:
            moved.append(t)
    compared = f"the insert, update and delete counters of {len(held['tables'])} table(s)"
    basis = f"the activity snapshot of {held['at'][:16]}"
    level = "each table's insert, update and delete counters (statistics)"
    if moved:
        return Answer(CHANGED, compared, level=level, basis=basis,
                      details=[f"rows inserted, updated or deleted in {len(moved)} table(s): "
                               + ", ".join(f"{s}.{t}" for s, t in sorted(moved)[:5])])
    if reset or unknown:
        why = []
        if reset:
            why.append(f"the counters were reset on {len(reset)} table(s), so change since the snapshot cannot be told")
        if unknown:
            why.append(f"no counters to compare for {len(unknown)} table(s)")
        return Answer(COULD_NOT_TELL, compared, details=why, basis=basis)
    return Answer(UNCHANGED, compared, level=level, basis=basis)


# ── file systems ────────────────────────────────────────────────────────────────────────────────────────────────────

def _check_filesystem(registry, slug: str, opts: dict, **_) -> Answer:
    from resource_explorer import mount_source

    fs = registry.get_filesystem(slug)
    protocol = str(getattr(fs, "protocol", "local") or "local")
    if protocol != "local":
        return Answer(COULD_NOT_TELL, "nothing compared",
                      details=[f"method not available for a {protocol} file system yet (local paths only)"])
    runs = registry.list_filesystem_walk_runs(slug)
    if not runs:
        lead = ("Egeria leads this survey and RE keeps no file detail" if _egeria_leads(registry, fs)
                else "RE keeps no file detail of this file system to compare with")
        return Answer(COULD_NOT_TELL, "nothing compared", details=[lead])
    since = _egeria_surveyed_since(registry, slug, str(runs[0].get("run_id") or ""))
    if since:
        again = "Detail every file" if _egeria_leads(registry, fs) else "Survey again"
        why = (f"Egeria surveyed it at {since[:16]}, after RE's newest file detail, and RE keeps none for that survey; "
               f"{again} gives RE new file detail to compare with")
        return Answer(COULD_NOT_TELL, "nothing compared", details=[why])
    root = Path(fs.local_mount_point).expanduser()
    if not root.is_dir():
        return Answer(COULD_NOT_TELL, "nothing compared", details=["source unreachable: the path cannot be read here"])
    try:
        mount_source.check(fs)
    except mount_source.SourceChanged as exc:
        return Answer(COULD_NOT_TELL, "nothing compared", details=[str(exc)])
    walk = runs[0]
    depth = opts["depth"]
    live = _list_top(root, depth, bounds()["filesystem_entries"])
    if isinstance(live, str):
        return Answer(COULD_NOT_TELL, "nothing compared", details=[live])
    files, folders = live
    held_rows = [r for r in registry.list_filesystem_walk_files(slug, walk["run_id"]) if int(r.get("folder_depth") or 0) < depth]
    held = {r["file_path"]: (int(r.get("size_bytes") or 0), str(r.get("modified_at") or "")) for r in held_rows}
    held_folders = {r["file_path"].split("/", 1)[0] for r in registry.list_filesystem_walk_files(slug, walk["run_id"])
                    if "/" in r["file_path"]}
    capped = _walk_capped(registry, slug, walk["run_id"])
    details = []
    added = sorted(files.keys() - held.keys())
    removed = sorted(held.keys() - files.keys())
    differ = sorted(p for p in files.keys() & held.keys() if files[p] != held[p])
    if removed:
        details.append(f"{len(removed)} file(s) gone: " + ", ".join(removed[:5]))
    if differ:
        details.append(f"{len(differ)} file(s) changed size or modified time: " + ", ".join(differ[:5]))
    if added and not capped:
        details.append(f"{len(added)} file(s) added: " + ", ".join(added[:5]))
    gone_folders = sorted(held_folders - folders) if depth >= 1 else []
    if gone_folders:
        details.append(f"{len(gone_folders)} first-level folder(s) gone: " + ", ".join(gone_folders[:5]))
    levels = "the top folder" if depth == 1 else "the top two folder levels"
    compared = (f"{len(files)} file(s) directly in {levels} and {len(folders)} first-level folder(s), "
                f"listed at most {bounds()['filesystem_entries']:,} entries")
    basis = (f"the file detail of {walk['run_id'][:16]}; folders by name and the files directly in them: a gone folder is "
             "seen, a new folder only by its files, so a new empty folder is not seen")
    level = f"{levels} (files directly there: path, size, modified time); changes deeper down are not seen"
    if details:
        return Answer(CHANGED, compared, level=level, details=details, basis=basis)
    if added and capped:
        return Answer(COULD_NOT_TELL, compared, basis=basis,
                      details=[(f"{len(added)} file(s) here are not in the stored file detail, which stopped at a limit, so "
                                "whether they are new cannot be told")])
    return Answer(UNCHANGED, compared, level=level, basis=basis)


def _egeria_surveyed_since(registry, slug: str, walk: str) -> str:
    """When Egeria's newest completed Folder Survey was, if later than RE's walk `walk`; else ""."""
    from resource_explorer.folder_survey_view import newest_egeria_report
    from resource_explorer.start_summary import parse_time

    at = str((newest_egeria_report(registry, slug) or {}).get("at") or "")
    when, walked = parse_time(at), parse_time(walk)
    return at if when is not None and walked is not None and when > walked else ""


def _egeria_leads(registry, fs) -> bool:
    """Whether Egeria's Folder Survey leads this file system, verified or expected to (the stored reach probe; registry
    only)."""
    from resource_explorer import file_reach

    try:
        return file_reach.fork_for(registry, fs).surveyor == file_reach.SURVEYOR_EGERIA
    except Exception:  # noqa: BLE001 -- not knowing who leads is said as "no walk", which is true either way
        return False


def _list_top(root: Path, depth: int, max_entries: int):
    """({relative path: (size, modified iso)} for the files directly in the top folder and, at depth 2, in each
    first-level folder; {first-level folder names}), or the words why not. The walk's own rules: noise directories are
    not entered, linked directories are not followed, a file's time is its stat's modified time as the walk keeps it."""
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import IGNORE_DIRS

    files: dict[str, tuple[int, str]] = {}
    folders: set[str] = set()
    seen = 0

    def visit(folder: Path, prefix: str, level: int) -> str:
        nonlocal seen
        try:
            entries = list(os.scandir(folder))
        except OSError as exc:
            return f"source unreachable: {prefix or 'the top folder'} cannot be listed ({exc.strerror or 'error'})"
        for e in entries:
            seen += 1
            if seen > max_entries:
                return f"the top {depth} level(s) hold more than {max_entries:,} entries: past the listing bound"
            rel = f"{prefix}{e.name}"
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name in IGNORE_DIRS:
                        continue
                    if level == 0:
                        folders.add(e.name)
                        if depth >= 2:
                            why = visit(Path(e.path), f"{rel}/", 1)
                            if why:
                                return why
                    continue
                if e.is_dir():                                   # a link to a directory: not followed
                    continue
                st = os.stat(e.path)
            except OSError:
                continue
            # The walk's own form (local_filesystem_surveyor: naive UTC isoformat), so the two compare as text
            files[rel] = (st.st_size, datetime.fromtimestamp(st.st_mtime, UTC).replace(tzinfo=None).isoformat())
        return ""

    why = visit(root, "", 0)
    return why or (files, folders)


def _walk_capped(registry, slug: str, run_id: str) -> bool:
    import json

    with registry._conn() as conn:
        r = conn.execute("SELECT survey_data FROM filesystem_surveys WHERE filesystem_slug = ? AND surveyed_at = ?",
                         (registry._normalize_slug(slug), run_id)).fetchone()
    if not r:
        return True                                              # cannot tell: treated as capped (never "new")
    try:
        data = json.loads(r["survey_data"] if hasattr(r, "keys") else r[0]) or {}
    except (TypeError, ValueError):
        return True
    return bool((data.get("walk_limits") or {}).get("capped"))


# ── batches: "Check all for changes" on a work list or investigation ──────────────────────────────────────────────────

#: The most GitHub requests one batch may make (one per repository member). Past it, members say could_not_tell.
GITHUB_CALLS_ENV, DEFAULT_GITHUB_CALLS = "RE_CHANGE_CHECK_MAX_GITHUB_CALLS", 50
BATCH_REF = "change_check_batch:"
#: When GitHub said its rate limit is spent: (reset words, until epoch). Later repository checks before then say so
#: without asking again.
_github_spent: dict[str, object] = {}


def enqueue_batch(registry, members: list[tuple[str, str]], *, actor: str, scope: str) -> dict:
    """Queue one check per member, defaults for each kind. Returns `{batch_id, scope, queued, not_checked}`; a member
    RE does not read (an unknown kind) or one past the GitHub call bound is answered at once with could_not_tell."""
    batch_id = str(uuid.uuid4())
    budget = _int_env(GITHUB_CALLS_ENV, DEFAULT_GITHUB_CALLS)
    queued, not_checked = [], []
    for entity_type, slug in members:
        check_id = str(uuid.uuid4())
        try:
            kind = normalise_kind(entity_type)
        except CheckRefused:
            not_checked.append({"kind": entity_type, "slug": slug, "words": f"a {entity_type} is not read"})
            continue
        if kind == "repo":
            if budget <= 0:
                _keep_refused(registry, kind, slug, check_id, actor,
                              f"this batch's GitHub call bound ({_int_env(GITHUB_CALLS_ENV, DEFAULT_GITHUB_CALLS)}, "
                              f"set by {GITHUB_CALLS_ENV}) is spent", batch_id=batch_id)
                not_checked.append({"kind": kind, "slug": slug, "id": check_id, "words": "GitHub call bound spent"})
                continue
            budget -= 1
        registry.enqueue_run("change_check_run", {"kind": kind, "slug": slug, "check_id": check_id, "actor": actor,
                                                  "batch_id": batch_id},
                             requested_by=actor, result_ref=BATCH_REF + batch_id, run_id=check_id)
        queued.append({"kind": kind, "slug": slug, "id": check_id})
    return {"batch_id": batch_id, "scope": scope, "queued": queued, "not_checked": not_checked}


def run_queued(target: dict) -> bool:
    """The queue handler's body. True when an answer was kept (could_not_tell included)."""
    from resource_explorer.registry import ProjectRegistry

    registry = ProjectRegistry()
    kind, slug, check_id = target.get("kind", ""), target.get("slug", ""), target.get("check_id", "")
    if not check_id:
        return False
    try:
        run_check(registry, kind, slug, actor=target.get("actor", ""), check_id=check_id,
                  batch_id=target.get("batch_id", ""))
    except CheckRefused as exc:
        _keep_refused(registry, kind, slug, check_id, target.get("actor", ""), exc.words,
                      batch_id=target.get("batch_id", ""))
    return True


def _keep_refused(registry, kind: str, slug: str, check_id: str, actor: str, words: str, *, batch_id: str = "") -> None:
    out = {"id": check_id, "kind": kind, "slug": slug, "result": COULD_NOT_TELL, "compared": "nothing compared",
           "level": "", "details": [words], "basis": "", "method": "", "options": {}, "checked_at": _now(),
           "actor": actor, "batch_id": batch_id}
    try:
        out["slug"], name = _resolve(registry, kind, slug)
    except CheckRefused:
        name = slug
    _keep(registry, out, name)


def batch_summary(registry, batch_id: str) -> dict | None:
    """`{batch_id, counts: {changed, unchanged_at_level, could_not_tell, waiting}, words, checks}`; None when no such
    batch. "4 changed, 10 unchanged, 1 could not tell" (and "2 still waiting" while any are queued)."""
    with registry._conn() as conn:
        runs = [dict(r) for r in conn.execute("SELECT id, state FROM runs WHERE result_ref = ?",
                                              (BATCH_REF + batch_id,)).fetchall()]
        # The batch id is a uuid (no LIKE wildcard in it); the answer is stored as json.dumps writes it.
        kept = conn.execute("SELECT metrics FROM step_runs WHERE step_key = ? AND metrics LIKE ?",
                            (STEP_KEY, f'%"batch_id": "{batch_id}"%')).fetchall()
    answers = {}
    for r in kept:
        m = _decode(r)
        if m.get("batch_id") == batch_id:
            answers[m.get("id")] = m
    if not runs and not answers:
        return None
    counts = {CHANGED: 0, UNCHANGED: 0, COULD_NOT_TELL: 0, "waiting": 0}
    checks = list(answers.values())
    for a in checks:
        counts[a["result"]] = counts.get(a["result"], 0) + 1
    for r in runs:
        if r["id"] not in answers:
            if r["state"] in ("queued", "claimed", "running"):
                counts["waiting"] += 1
                checks.append({"id": r["id"], "state": r["state"]})
            else:
                counts[COULD_NOT_TELL] += 1
                checks.append({"id": r["id"], "state": r["state"], "result": COULD_NOT_TELL,
                               "details": ["the check did not finish"]})
    words = f"{counts[CHANGED]} changed, {counts[UNCHANGED]} unchanged, {counts[COULD_NOT_TELL]} could not tell"
    if counts["waiting"]:
        words += f", {counts['waiting']} still waiting"
    return {"batch_id": batch_id, "counts": counts, "words": words, "checks": checks}


def queued_state(registry, check_id: str) -> dict | None:
    """A queued check with no answer yet: `{id, state}` from the run queue; None when there is no such run."""
    with registry._conn() as conn:
        r = conn.execute("SELECT id, state, error FROM runs WHERE id = ? AND kind = 'change_check_run'",
                         (check_id,)).fetchone()
    return {"id": r["id"], "state": r["state"]} if r else None


_CHECKS = {"repo": _check_repo, "open_data": _check_open_data, "database": _check_database,
           "filesystem": _check_filesystem}
