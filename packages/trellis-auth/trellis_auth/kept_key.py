"""The sign-in key an app makes for itself when none is set, and keeps.

`kept_key("resource-explorer")` returns the same random key to every process of that app: the first one to ask makes it,
the others read it. It is a file only the app's own user can read, at `<root>/<app>/sign-in.key`, where the root is
`TRELLIS_KEY_DIR` (a container sets it to its persistent volume), else the folder the command line keeps its session in.

There is no second choice. A key that cannot be made, read or trusted raises `KeyUnavailable`, whose words say what to
set, and the app does not start.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path

from trellis_auth.session_file import config_root

logger = logging.getLogger(__name__)

KEY_FILENAME = "sign-in.key"
KEY_DIR_VARIABLE = "TRELLIS_KEY_DIR"
_A_KEY = re.compile(r"[0-9a-f]{64}")

_kept: dict[Path, str] = {}


class KeyUnavailable(RuntimeError):
    """No sign-in key is set, and the app's own cannot be made, read or trusted."""


def key_path(app_name: str, root: str = "") -> Path:
    root = (root or os.environ.get(KEY_DIR_VARIABLE, "")).strip()
    folder = Path(root).expanduser() if root else config_root()
    if not folder.is_absolute():                # processes started in different folders would each keep their own
        raise ValueError(f"{folder} is not a full path")
    return folder / app_name / KEY_FILENAME


def kept_key(app_name: str, root: str = "") -> str:
    """The key `app_name` keeps, made now if there is none. Read from disk once per process. `root`: `TRELLIS_KEY_DIR` as
    the app's own settings read it, for one that reads `.env` without putting it in the environment."""
    try:
        path = key_path(app_name, root)
        if path not in _kept:
            try:
                key = _read(path)
            except FileNotFoundError:
                _make(path)
                key = _read(path)                       # whichever process made it: what is on disk is the key
            _kept[path] = key
        return _kept[path]
    except (OSError, RuntimeError, ValueError) as exc:  # RuntimeError: no home folder
        raise KeyUnavailable(
            f"No sign-in key is set, and {app_name} could not keep one of its own: {exc}. Set TRELLIS_JWT_SECRET to a value "
            f"of your own (openssl rand -hex 32), or set {KEY_DIR_VARIABLE} to a folder this user can write to, then start "
            "it again.") from exc


def forget_kept_keys() -> None:
    """Read the key again on the next call: for tests."""
    _kept.clear()


def _read(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="ascii", errors="replace") as fh:
        found = os.fstat(fh.fileno())
        if not stat.S_ISREG(found.st_mode):
            raise ValueError(f"{path} is not a file")
        if found.st_uid != os.geteuid():
            raise ValueError(f"{path} belongs to another user")
        if found.st_mode & 0o077:
            raise ValueError(f"{path} can be opened by other users; delete it and a new one is made")
        key = fh.read(200).strip()
    if not _A_KEY.fullmatch(key):
        raise ValueError(f"{path} does not hold a key; delete it and a new one is made")
    return key


def _make(path: Path) -> None:
    """Write a new key under another name, then give it its own name only if nobody has yet: a process that starts at the
    same moment finds the whole key or none, never part of one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".sign-in-")            # exclusive, and 0600
    try:
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(secrets.token_hex(32) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(name, path)
            logger.warning("No sign-in key is set, so one was made and is kept in %s.", path)
        except FileExistsError:
            pass                                                                # another process made it first
    finally:
        os.unlink(name)
