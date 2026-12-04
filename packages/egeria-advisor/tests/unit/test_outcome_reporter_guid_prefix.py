"""The outcome report reads the GUID out of a processor message ("... (GUID: <guid>)") whole: Egeria may give it after
one type name and a hyphen ("FileFolder-<uuid>"), and the prefix is part of the GUID.

The vectors are the ones Resource Explorer's GUID check uses (pyegeria 6.3.7's `is_guid_reference` shape): each accepted
value is extracted exactly; nothing is extracted for a rejected one.
"""
from __future__ import annotations

import pytest

from advisor.agents.outcome_reporter import OutcomeReporter

U = "3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b"
ACCEPT = [U, U.upper(), f" {U} ", f"{U}\n", f"FileFolder-{U}", f"FILEFOLDER-{U}", f"filefolder-{U}",
          f"Glossary2-{U}"]
REJECT = [f"9Folder-{U}", f"File_Folder-{U}", f"Run-Extract-{U}", f"FileFolder{U}", f"FileFolder--{U}", f"-{U}",
          f"{U}-extra", f"{U}ab", f"FileFolder-{U}-x", f"File Folder-{U}", U.replace("3f", "3g", 1), U[:-1],
          "Glossary::name", "", "   ", None]


def _extract(value):
    text = "" if value is None else value.strip()
    m = OutcomeReporter._GUID_IN_MSG_RE.search(f"Executed Create Folder (GUID: {text})")
    return m.group(1) if m else None


@pytest.mark.parametrize("value", ACCEPT)
def test_a_plain_or_prefixed_guid_is_extracted_whole(value):
    assert _extract(value) == value.strip()


@pytest.mark.parametrize("value", REJECT)
def test_nothing_is_extracted_for_a_value_that_is_not_a_guid(value):
    assert _extract(value) is None


def test_a_prefixed_guid_is_still_found_and_counted_once_by_the_presence_check():
    text = f"created (GUID: FileFolder-{U})"
    assert OutcomeReporter._GUID_RE.search(text) and len(OutcomeReporter._GUID_RE.findall(text)) == 1
