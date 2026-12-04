"""Egeria GUIDs where a value may be a GUID or a name.

Egeria gives a GUID either as a bare UUID or as a UUID after one type name and a hyphen ("FileFolder-<uuid>").
Both are GUIDs. A GUID is passed on exactly as Egeria gave it: no prefix is added or removed. The shape is
pyegeria's `is_guid_reference` (pyegeria.core.utils).
"""
from __future__ import annotations

import re

UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TYPE_PREFIX_PATTERN = r"[A-Za-z][A-Za-z0-9]*-"
#: The whole value: a UUID, optionally after ONE type name and a hyphen. "Run-Extract-<uuid>" is a name.
GUID_REFERENCE = re.compile(rf"^(?:{TYPE_PREFIX_PATTERN})?{UUID_PATTERN}$", re.IGNORECASE)


def is_guid_reference(value) -> bool:
    """True when `value`, stripped, is a GUID as Egeria gives one: plain or type-prefixed."""
    return isinstance(value, str) and bool(GUID_REFERENCE.match(value.strip()))
