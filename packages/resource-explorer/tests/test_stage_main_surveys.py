"""The survey each stage's "Survey & Results" tab opens with is a real one of that stage, and no analysis is without a place."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import resource_explorer
from resource_explorer.surveyors.analysis_catalog_reader import get_analyses
from resource_explorer.surveyors.repo_survey_definition_adapter import SURVEY_RESULT_DASHBOARDS
from resource_explorer.surveyors.survey_definition_docs import documented_definitions

JS = (Path(resource_explorer.__file__).parent / "web/static/next/db-stage-survey.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("name, kind", [("STAGE_MAIN_SURVEY", "database"), ("REPO_STAGE_MAIN_SURVEY", "repo")])
def test_each_stage_opens_with_a_survey_of_that_stage(name, kind):
    block = JS[JS.index(f"export const {name} = {{"):]
    found = re.findall(r"(\w+): \{ ref: 'GovActionProcess::(\w+)', name: '([^']+)' \}", block[:block.index("};")])
    assert [f[0] for f in found] == ["scouting", "discovery", "assessment", "analysis"]
    docs = documented_definitions()
    for stage, ref, words in found:
        assert (docs[ref].resource_type, docs[ref].survey_kind, docs[ref].display_name) == (kind, stage, words)


def test_every_repository_analysis_is_on_a_board_or_known_to_have_none():
    """The tab shows boards. An analysis on no board is in the list in the fold only: a new one must be decided, not missed."""
    on_a_board = {a for d in SURVEY_RESULT_DASHBOARDS.values() for a in d.analysis_ids}
    without = {a["id"] for a in get_analyses("repo", include_egeria_live=False)} - on_a_board
    assert without == {"repo_profile_refresh", "rag_ingestion", "website_ingestion", "egeria_publish"}
