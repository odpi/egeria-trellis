"""W2c D2: why a question has no answer, in a reader's words. The question catalog's own notes are written for the people
who build the answers ("GAP: ...", "design §16.5", field names) and never reach the row."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from resource_explorer.facts import FactLayer
from resource_explorer.question_reasons import _BY_QUESTION
from resource_explorer.registry import ProjectRegistry

CATALOG = yaml.safe_load((Path(__file__).resolve().parent.parent / "resource_explorer/configdata/question_catalog.yaml").read_text())
BUILDER_WORDS = re.compile(r"§|\bGAP\b|\bMIXED\b|\bPARTIAL\b|N/A|\bTrack \d|\bslice\b|\(proposed\)|unbuilt|[a-z]+_[a-z]+|\bcatalog\b", re.I)


@pytest.mark.parametrize("rtype", ["repo", "database", "filesystem"])
def test_no_row_without_an_answer_shows_a_builders_note(rtype, tmp_path):
    layer = FactLayer(ProjectRegistry(db_path=str(tmp_path / "r.db")), resource_type=rtype)
    shown = {q["id"]: layer.answer("any", q).blocked_reason for q in CATALOG[f"{rtype}_questions"]
             if not (q.get("answering") or {}).get("analysis_ids")}
    assert shown
    assert {i: w for i, w in shown.items() if BUILDER_WORDS.search(w)} == {}


def test_every_question_with_its_own_words_is_in_the_catalog():
    ids = {q["id"] for section, qs in CATALOG.items() if section.endswith("_questions") for q in qs}
    assert set(_BY_QUESTION) <= ids
