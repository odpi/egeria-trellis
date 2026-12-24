"""Move saved database logins to the encryption key that is set now (`resource-explorer repair move-saved-logins`).

Databases, database servers and named logins. Each password that the current key does not read is read with the key of a
process that had none set, or as it stands when it is not encrypted, and written again under the current key. One
transaction: all of it or none. Names and counts leave this module, never a value.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from resource_explorer.credential_crypto import (
    decrypt_db_password, decrypt_with_host_key, encrypt_db_password, is_encrypted, key_is_set,
)

NEEDS_A_KEY = ("No encryption key is set, so nothing was changed. Set TRELLIS_DB_CREDENTIAL_KEY to the value the web and "
               "worker processes use, then run this again.")

#: (what it is called, table, its key column, the columns that name a row)
_TABLES = (
    ("database", "databases", "slug", ("slug",)),
    ("database server", "db_servers", "slug", ("slug",)),
    ("named login", "database_logins", "id", ("database_slug", "owner", "name")),
)


class RekeyRefused(RuntimeError):
    """Nothing was changed; the message says why and holds no value."""


@dataclass
class RekeyReport:
    dry_run: bool
    moved: list[tuple[str, str]] = field(default_factory=list)          # (kind, name)
    already: list[tuple[str, str]] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)

    def summary(self) -> str:
        def of(rows):
            kinds = [k for k, *_ in _TABLES]
            return ", ".join(f"{n} {k}{'' if n == 1 else 's'}" for k in kinds if (n := sum(r[0] == k for r in rows))) or "none"

        return (f"{'would move' if self.dry_run else 'moved'}: {of(self.moved)}; already under this key: "
                f"{of(self.already)}; could not be moved: {of(self.unreadable)}")


def _readable(stored: str, former_hosts: tuple[str, ...]) -> tuple[str, str | None]:
    """("already", None), ("move", the password) or ("unreadable", None)."""
    if not is_encrypted(stored):
        return "move", stored
    try:
        decrypt_db_password(stored)
        return "already", None
    except ValueError:
        plain = decrypt_with_host_key(stored, former_hosts)
        return ("unreadable", None) if plain is None else ("move", plain)


NO_KEY_AT_START = ("no encryption key is set for saved logins. Set TRELLIS_DB_CREDENTIAL_KEY before you add a database or "
                   "a database server; without it, a login can't be saved under a name")


def log_at_startup(log: logging.Logger) -> None:
    """Warn when no key is set, or when saved logins are not under the key that is. Counts only; never fails the start."""
    if not key_is_set():
        log.warning("%s", NO_KEY_AT_START)
        return
    try:
        from resource_explorer.registry import ProjectRegistry

        report = move_saved_logins(ProjectRegistry(), dry_run=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not check whether the saved logins are under the encryption key: %s", type(exc).__name__)
        return
    if report.moved:
        log.warning("%d saved login(s) not yet under the encryption key that is set: stop the web and worker processes, "
                    "then run 'resource-explorer repair move-saved-logins'", len(report.moved))
    if report.unreadable:
        log.warning("%d saved login(s) can't be read with the encryption key that is set: "
                    "'resource-explorer repair move-saved-logins --dry-run' lists them", len(report.unreadable))


def move_saved_logins(registry, *, dry_run: bool = False, former_hosts: tuple[str, ...] = ()) -> RekeyReport:
    """See the module. A second run finds everything already moved. Raises `RekeyRefused` with nothing written."""
    if not key_is_set():
        raise RekeyRefused(NEEDS_A_KEY)
    report = RekeyReport(dry_run=dry_run)
    with registry.ambient_transaction() as conn:
        for kind, table, key, names in _TABLES:
            rows = conn.execute(f"SELECT {', '.join(dict.fromkeys((key, *names, 'db_password')))} FROM {table} "
                                f"ORDER BY {', '.join(names)}").fetchall()
            for row in rows:
                stored = row["db_password"] or ""
                if not stored:
                    continue
                entry = (kind, " / ".join(str(row[n]) for n in names))
                state, plain = _readable(stored, former_hosts)
                if state != "move":
                    (report.already if state == "already" else report.unreadable).append(entry)
                    continue
                if not dry_run:
                    done = conn.execute(f"UPDATE {table} SET db_password = ? WHERE {key} = ? AND db_password = ?",
                                        (encrypt_db_password(plain), row[key], stored))
                    if done.rowcount != 1:
                        raise RekeyRefused(f"The login of {entry[0]} {entry[1]} was changed by someone else meanwhile, so "
                                           f"nothing was moved. Stop the web and worker processes, then run this again.")
                report.moved.append(entry)
    return report
