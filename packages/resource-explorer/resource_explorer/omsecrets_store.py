"""RE's direct read/write access to the `.omsecrets` YAML file.

Background — docs/design-notes/exchange/REPLY-DATABASE-CREDENTIAL-CAPABILITY-
VISIBILITY.md §7: RE writes a credential to two places in the same
operation — its own registry (`registry.py`'s `databases.db_password`,
encrypted at rest via `credential_crypto.py`) and this file, which is the
"projection for the engine host". Egeria's own YAML secrets-store connector
(`YAMLSecretsFileConnector`) is what actually READS this file at survey
time; RE never asks Egeria to read a secret back (pyegeria exposes no such
API — see credential_crypto.py's docstring), it only keeps its own copy of
what it wrote in sync with what the engine host sees.

File shape — confirmed live against the real file in this dev environment
(`egeria-workspaces-fs/runtime-volumes/quickstart-platform-data/secrets/
resource-explorer.omsecrets`, hand-edited earlier this session), not
guessed from the design doc's paraphrase:

    ---
    secretsCollections:
      <collection name>:
        displayName: "<collection name>"
        refreshTimeInterval: 60
        secrets:
          userId: "<user>"
          clearPassword: "<password>"

Path configuration
-------------------
`config.egeria.secrets_store_local_path` (`EGERIA_SECRETS_STORE_LOCAL_PATH`)
is the host-visible path to this file — see that field's docstring in
config.py for why it is a SEPARATE setting from `secrets_store_path_name`
(that one is the engine-host-container path RE hands to Egeria, and is not
a path RE itself, running as a bare host process, can open). Empty by
default. Every function here degrades to a silent no-op when it is unset,
since most deployments (CI, a from-scratch checkout, a remote engine host)
have no host-visible path to this file at all — this must never be an
error, only "there is nothing to project to."
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import yaml

log = logging.getLogger(__name__)


def secrets_collection_name(db_slug: str) -> str:
    """The collection-name convention for a database's credential set —
    confirmed live this session: `"{slug}::PostgreSQL Secret"`. `db_slug` is
    already the full registry slug (e.g. `localhost_docker_coco_pharma`);
    nothing needs reconstructing from `server_slug`/`database_name`, since
    that's what the slug already encodes.

    Kept as the single definition RE uses; `surveyors/database/
    egeria_database_surveyor.py::_secrets_collection_name` predates this
    module and computes the same string independently for the native-survey
    path — not unified here to stay inside this change's stated scope
    (credential storage: registry.py/web/routes/databases.py/cli/main.py),
    but the two must be kept in sync by hand if the convention ever changes.
    """
    return f"{db_slug}::PostgreSQL Secret"


def local_path() -> str:
    """The configured host-visible `.omsecrets` path, or `""` if unset."""
    from resource_explorer.config import get_config

    return (get_config().egeria.secrets_store_local_path or "").strip()


class SecretsFileUnreadable(ValueError):
    """The secrets file exists and can't be read, so nothing may be written over it. The message names the kind of error
    and its line at most: the file's own text may hold a password."""

    def __init__(self, why: str):
        super().__init__(f"the secrets file exists and can't be read ({why})")


_TEXT = "tag:yaml.org,2002:str"
_MERGE = "tag:yaml.org,2002:merge"
_BINARY = "tag:yaml.org,2002:binary"
#: YAML's "no value": an unquoted null or ~, or nothing after the colon. Under `secrets` it stays no value.
_NULL = "tag:yaml.org,2002:null"
#: Where text is kept as typed: the collections' names, and everything under each collection's `secrets`.
_ROOT, _COLLECTIONS, _COLLECTION, _SECRETS = range(4)


def _text(node, *leave: str):
    """The scalar as the text in the file, unless its tag is one to leave or not one of YAML's own."""
    if not isinstance(node, yaml.ScalarNode) or not node.tag.startswith("tag:yaml.org,2002:") or node.tag in leave:
        return node
    return yaml.ScalarNode(_TEXT, node.value, node.start_mark, node.end_mark, node.style)


def _as_typed(node, place: int, done: dict):
    """The YAML node with the file's text kept where `place` says it is text: "007", "yes" and "1.50" stay those words.
    Every changed node is a copy, because an anchor may use the same node in a place where it is a number."""
    key = (id(node), place)
    if key in done:
        return done[key]
    if isinstance(node, yaml.ScalarNode):
        done[key] = _text(node, _NULL, _BINARY) if place == _SECRETS else node
        return done[key]
    copy = done[key] = type(node)(node.tag, [], node.start_mark, node.end_mark, node.flow_style)
    if isinstance(node, yaml.SequenceNode):
        copy.value.extend(_as_typed(n, place, done) for n in node.value)
        return copy
    for name, value in node.value:
        inner = place
        if name.tag != _MERGE:                        # "<<" brings in another mapping's entries at this same place
            if place in (_COLLECTIONS, _SECRETS):
                name = _text(name, _BINARY)
            inner = {_ROOT: _COLLECTIONS if name.value == "secretsCollections" else None, _COLLECTIONS: _COLLECTION,
                     _COLLECTION: _SECRETS if name.value == "secrets" else None, _SECRETS: _SECRETS}[place]
        copy.value.append((name, value if inner is None else _as_typed(value, inner, done)))
    return copy


def _parse(stream):
    """`yaml.safe_load`, with text kept as it was typed (`_as_typed`)."""
    loader = yaml.SafeLoader(stream)
    try:
        node = loader.get_single_node()
        return None if node is None else loader.construct_document(_as_typed(node, _ROOT, {}))
    finally:
        loader.dispose()


def read(path: str) -> dict:
    """The file's content, with `secretsCollections` always a mapping. Everything under a collection's `secrets` is text,
    exactly as it was typed, or None where it has no value, so a write puts back what it read. No file, or an empty one, is
    an empty store. Raises SecretsFileUnreadable when the file can't be opened, isn't valid YAML or isn't the expected
    shape."""
    try:
        with open(path) as f:
            data = _parse(f)
    except FileNotFoundError:
        data = None
    except (OSError, yaml.YAMLError, ValueError, RecursionError) as exc:
        mark = getattr(exc, "problem_mark", None)
        why = type(exc).__name__ + (f" at line {mark.line + 1}" if mark is not None else "")
        raise SecretsFileUnreadable(why) from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise SecretsFileUnreadable("it isn't a mapping")
    if data.get("secretsCollections") is None:
        data["secretsCollections"] = {}
    if not isinstance(data["secretsCollections"], dict):
        raise SecretsFileUnreadable("secretsCollections isn't a mapping")
    return data


def _load(path: str) -> dict:
    """`read` for a caller that only looks: a file that can't be read is logged and answers an empty store. Never for a
    caller that writes the answer back."""
    try:
        return read(path)
    except SecretsFileUnreadable as exc:
        log.warning("omsecrets_store: %s: %s", path, exc)
        return {"secretsCollections": {}}


def _save(path: str, data: dict) -> None:
    """Write the file atomically: a temp file in the same directory, then a
    rename, so Egeria's per-action read never sees a half-written file. The
    mode matches what the previous in-place writer produced: an existing
    file keeps its mode, a new one gets the umask default (this writer never
    set restrictive permissions; the file is bind-mounted into the engine
    container, whose user must still be able to read it)."""
    import tempfile

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = p.stat().st_mode & 0o7777
    except OSError:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("---\n")
            yaml.safe_dump(data, f, default_flow_style=False, sort_keys=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_credential(
    collection_name: str,
    user_id: str,
    clear_password: str,
    *,
    path: str | None = None,
    refresh_time_interval: int = 60,
    extra_secrets: dict[str, str] | None = None,
) -> bool:
    """Write/update one secrets collection entry. No-op (returns False) when
    no local path is configured — this is the expected, common case, never
    logged as an error. Returns True when the file was actually written.
    `extra_secrets` adds named secrets beside userId/clearPassword (an S3
    session token); empty values are not written.
    Raises SecretsFileUnreadable, and leaves the file as it is, when the file
    exists and can't be read: writing would drop every other login in it."""
    target = path if path is not None else local_path()
    if not target:
        return False
    data = read(target)
    secrets = {"userId": user_id, "clearPassword": clear_password}
    secrets.update({k: v for k, v in (extra_secrets or {}).items() if v})
    data["secretsCollections"][collection_name] = {
        "displayName": collection_name,
        "refreshTimeInterval": refresh_time_interval,
        "secrets": secrets,
    }
    _save(target, data)
    return True


def project_database_login(slug: str, user: str, password: str) -> str:
    """Write a database's login into the file for Egeria's surveys, after the registry has stored it. "" when that is done or
    no file is configured; when the file can't be read it is left as it is, and this is the sentence that says so."""
    try:
        write_credential(secrets_collection_name(slug), user, password)
    except SecretsFileUnreadable as exc:
        return (f"The login is stored here, but Egeria's surveys won't have it yet: {exc}. Repair that file on the server, "
                f"then run: resource-explorer database reproject-secrets {slug}")
    return ""


def collection_names(path: str | None = None) -> set[str]:
    """Every collection name currently present in the `.omsecrets` file, or
    an empty set when no local path is configured or the file doesn't exist
    yet — both are "nothing to compare against," not an error."""
    target = path if path is not None else local_path()
    if not target or not os.path.exists(target):
        return set()
    data = _load(target)
    return set(data.get("secretsCollections", {}).keys())


def has_collection(collection_name: str, path: str | None = None) -> bool:
    return collection_name in collection_names(path=path)
