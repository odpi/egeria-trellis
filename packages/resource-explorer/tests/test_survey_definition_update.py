"""An Egeria kept through an upgrade keeps the older surveys. `survey_definition_update` sends only what is missing, and
until it has run the page and the run say which steps Egeria's copy does not have.

The fake Egeria below is built from the commands it is sent, so "a second run sends nothing" and "no link is made twice"
are read from what it holds, not from what the code says it did."""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from resource_explorer import engine_host
from resource_explorer.surveyors import survey_definition_docs as docs
from resource_explorer.surveyors import survey_definition_reader as reader_module
from resource_explorer.surveyors import survey_definition_update as update
from resource_explorer.surveyors.survey_definition_executor import behind_words
from resource_explorer.workflows import survey_update

ANALYSIS = docs.definition_docs_dir().parent / "survey-definitions-database" / "database-survey-definition-analysis.md"
STEP = "GovActionProcessStep::DatabaseAnalysisSurvey::"
LAST = STEP + "glossary_term_suggestions"


class FakeEgeria:
    """What Egeria holds, and the reader's and the lookup's answers about it."""

    def __init__(self):
        self.elements, self.firsts, self.links, self.executors, self.scopes = {}, [], [], [], []
        self.questions, self.sent, self.refuse = set(), [], ""

    # -- being written to
    def run(self, path):
        if self.refuse:
            return False, self.refuse
        for heading, block in update.split_commands(Path(path).read_text()):
            v = lambda name, b=block: update._value(b, name)  # noqa: E731
            self.sent.append(heading)
            if heading in (docs.CREATE_STEP, docs.CREATE_PROCESS):
                self.elements.setdefault(v("Qualified Name"), f"guid-{len(self.sent)}")
            elif heading == update.LINK_FIRST:
                self.firsts.append(v("Governance Action Process Step"))
            elif heading == docs.LINK_NEXT:
                self.links.append((v("Governance Action Process Step"), v("Next Governance Action Process Step"), v("Guard") or "Any"))
            elif heading == update.LINK_EXECUTOR:
                self.executors.append(v("Governance Action Type"))
            else:
                self.scopes.append(v("Scope Reference"))
        return True, "ok"

    # -- the reader
    def connect(self):
        pass

    def _connect_metadata_expert(self):
        return self

    def lookup_process(self, qn):
        return SimpleNamespace(guid=self.elements.get(qn), errors=[])

    def step_links(self, guid):
        return ([{"previousProcessStep": {"uniqueName": a}, "nextProcessStep": {"uniqueName": b}, "guard": g,
                  "nextProcessStepLinkGUID": f"l{i}"} for i, (a, b, g) in enumerate(self.links)], (self.firsts or [""])[0])

    def get_live_scopes(self, guid):
        return [{"elementHeader": {"guid": f"q{i}", "type": {"typeName": "GlossaryTerm"}}, "properties": {"displayName": q}}
                for i, q in enumerate(self.scopes)]

    def resolve_question_guid(self, q):
        return "g" if q in self.questions else None

    def reconcile_step_links(self, guid, group, keys):
        from resource_explorer.surveyors.survey_definition_reconciler import diff_links, expected_edges_from_document
        out = diff_links(self.step_links(guid)[0], expected_edges_from_document(group, docs.document_for(group)), group)
        drop = {r.link_guid for r in out.to_remove}
        self.links = [x for i, x in enumerate(self.links) if f"l{i}" not in drop]
        return out

    # -- the metadata expert
    def get_all_related_elements(self, guid, graph_query_depth):
        qn = next(k for k, v in self.elements.items() if v == guid)
        n = self.executors.count(qn)
        return {"elementList": [{"type": {"typeName": "GovernanceActionExecutor"}, "relationshipGUID": f"r{i}", "element": {
            "elementGUID": "e", "elementProperties": {"propertiesAsStrings": {"qualifiedName": engine_host.ENGINE_QUALIFIED_NAME}}}}
            for i in range(n)]}


@pytest.fixture
def egeria(monkeypatch):
    fake = FakeEgeria()
    monkeypatch.setattr("resource_explorer.egeria_lookup.guid_by_qualified_name", lambda expert, qn, **_: fake.elements.get(qn))
    fake.elements[engine_host.ENGINE_QUALIFIED_NAME] = "engine"
    fake.questions = set(docs.parse_document(ANALYSIS).scoped_by)
    return fake


def _older(tmp_path) -> Path:
    """The Analysis survey as an earlier version shipped it: no last step, no link to it, one question fewer."""
    blocks = [b for b in re.split(r"(?m)^___\s*$", ANALYSIS.read_text()) if LAST not in b]
    p = tmp_path / ANALYSIS.name
    p.write_text("\n___\n".join(blocks[:-1]))
    return p


def test_an_older_survey_gets_only_what_it_lacks(egeria, tmp_path):
    assert egeria.run(_older(tmp_path))[0]
    egeria.sent.clear()
    plan = update.plan_definition(egeria, ANALYSIS)
    assert plan.new_steps == ["Glossary Term Suggestions"] and not plan.is_new
    assert [k for k, _ in plan.blocks] == ["step", "step order link", "engine link", "question link"]
    assert plan.words() == ("new step: Glossary Term Suggestions · 1 step order link to add · 1 engine link to add · "
                            "1 question link to add")
    left = update.apply_plan(egeria, ANALYSIS, plan, run_document=egeria.run)
    assert left.nothing_to_do and left.words() == "up to date"
    assert len(egeria.sent) == 4, "nothing that was there is sent again"
    for held in (egeria.links, egeria.executors, egeria.scopes, egeria.firsts):
        assert len(held) == len(set(held)), "no second link"


def test_a_survey_egeria_does_not_have_is_sent_whole_and_a_second_run_sends_nothing(egeria):
    plan = update.plan_definition(egeria, ANALYSIS)
    assert plan.is_new and plan.words() == "not in Egeria yet: 9 steps"
    assert update.apply_plan(egeria, ANALYSIS, plan, run_document=egeria.run).nothing_to_do
    n = len(egeria.sent)
    again = update.plan_definition(egeria, ANALYSIS)
    assert again.nothing_to_do
    update.apply_plan(egeria, ANALYSIS, again, run_document=egeria.run)
    assert len(egeria.sent) == n


def test_a_step_inserted_in_the_middle_removes_the_old_order(egeria, tmp_path):
    egeria.run(ANALYSIS)
    keys = docs.parse_document(ANALYSIS).steps
    a, mid, b = (STEP + k for k in keys[1:4])
    egeria.links = [x for x in egeria.links if mid not in x[:2]] + [(a, b, "Any")]
    del egeria.elements[mid]
    egeria.executors.remove(mid)
    plan = update.plan_definition(egeria, ANALYSIS)
    assert plan.stale_links == 1 and "1 old step link to remove" in plan.words()
    assert update.apply_plan(egeria, ANALYSIS, plan, run_document=egeria.run).nothing_to_do
    assert (a, b, "Any") not in egeria.links


def test_what_cannot_be_read_or_done_is_never_called_missing(egeria, monkeypatch, tmp_path):
    egeria.run(ANALYSIS)
    monkeypatch.setattr(egeria, "lookup_process", lambda qn: SimpleNamespace(guid=None, errors=["timed out"]))
    with pytest.raises(update.CannotUpdate, match="timed out"):
        update.plan_definition(egeria, ANALYSIS)
    monkeypatch.undo()
    with pytest.raises(update.CannotUpdate, match="starts with another step"):
        update.missing_commands(ANALYSIS.read_text(), survey_present=True, steps_present=set(), first_step=STEP + "other",
                                edges=set(), executors=set(), scopes=set())
    with pytest.raises(update.CannotUpdate, match="does not know: Delete Everything"):
        update.split_commands("## Delete Everything\n### Name\nx\n")


def test_every_shipped_survey_document_can_be_read_by_the_update():
    paths = update.survey_documents()
    assert len(paths) >= 17
    for p in paths:
        assert {h for h, _ in update.split_commands(p.read_text())} <= set(update._KINDS), p.name


def _run(monkeypatch, egeria, *, check=False, paths=(ANALYSIS,)):
    said, rows = [], []
    monkeypatch.setattr(update, "survey_documents", lambda: list(paths))
    monkeypatch.setattr("resource_explorer.bootstrap._run_dr_egeria", egeria.run)
    code = survey_update._update(check, said.append, egeria, SimpleNamespace(write_activity=rows.append))
    return code, said, rows


def test_check_writes_nothing_and_says_so_in_its_exit_code(egeria, monkeypatch, tmp_path):
    egeria.run(_older(tmp_path))
    n = len(egeria.sent)
    code, said, rows = _run(monkeypatch, egeria, check=True)
    assert (code, len(egeria.sent), rows) == (1, n, [])
    assert said[-1] == "1 survey to update"
    code, said, rows = _run(monkeypatch, egeria)
    assert code == 0 and said[-1] == "1 of 1 surveys updated in Egeria" and [r.status for r in rows] == ["ok"]
    assert _run(monkeypatch, egeria, check=True)[:2] == (0, ["Database Analysis Survey: up to date",
                                                            "Every survey in Egeria is up to date"])


def test_a_question_egeria_lacks_is_added_before_the_link_to_it(egeria, monkeypatch, tmp_path):
    egeria.run(_older(tmp_path))
    gone = docs.parse_document(ANALYSIS).scoped_by[-1]
    egeria.questions.discard(gone)
    order = []
    monkeypatch.setattr(update, "add_questions", lambda: order.append(len(egeria.sent)))
    before = len(egeria.sent)
    code, said, _ = _run(monkeypatch, egeria)
    assert code == 0 and order == [before], "the questions go first"
    assert any("does not have 1 that these surveys answer" in s for s in said)


def test_a_refused_command_is_said_and_counted(egeria, monkeypatch, tmp_path):
    egeria.run(_older(tmp_path))
    egeria.refuse = "1 of 4 commands failed"
    code, said, rows = _run(monkeypatch, egeria)
    assert code == 1 and "not updated: Egeria did not take all of it: 1 of 4 commands failed" in said[-2]
    assert rows[0].status == "error" and said[-1] == "0 of 1 surveys updated in Egeria · 1 not done"


def test_without_the_engine_nothing_is_sent(egeria, monkeypatch):
    del egeria.elements[engine_host.ENGINE_QUALIFIED_NAME]
    code, said, rows = _run(monkeypatch, egeria)
    assert (code, egeria.sent, rows) == (1, [], []) and "Nothing was changed" in said[0]


# ── until it has been updated ────────────────────────────────────────────────

def _survey(keys):
    return SimpleNamespace(qualified_name="GovActionProcess::DatabaseAnalysisSurvey",
                           steps=[SimpleNamespace(qualified_name=STEP + k) for k in keys])


def test_a_run_of_an_older_copy_names_the_step_it_left_out():
    keys = docs.parse_document(ANALYSIS).steps
    assert behind_words(_survey(keys)) == ""
    assert behind_words(_survey(keys[:-1])) == "1 step not in Egeria's copy of this survey: Glossary Term Suggestions"
    assert behind_words(SimpleNamespace(qualified_name="GovActionProcess::Someone's", steps=[])) == ""


def test_steps_not_in_egeria_is_empty_until_the_survey_has_been_read(monkeypatch):
    from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReaderError

    reader_module.clear_caches()
    names = [STEP + "one", STEP + "two"]
    assert reader_module.steps_not_in_egeria("P", names) == [], "not read yet is not missing"
    seen = reader_module._steps_seen
    seen["P"] = {"steps": {names[0]}, "at": reader_module.time.monotonic(), "guid": "g"}
    calls = []

    class Reader:
        def fetch(self, guid):
            calls.append(guid)
            seen["P"] = {"steps": set(names), "at": reader_module.time.monotonic(), "guid": guid}

    assert reader_module.steps_not_in_egeria("P", names, reader=Reader()) == [names[1]] and not calls
    seen["P"]["at"] -= reader_module._CANDIDATES_CACHE_TTL_SECONDS + 1

    class Away:
        def fetch(self, guid):
            raise SurveyDefinitionReaderError("away")

    assert reader_module.steps_not_in_egeria("P", names, reader=Away()) == [names[1]], "what was last seen stands"
    assert reader_module.steps_not_in_egeria("P", names, reader=Reader()) == [] and calls == ["g"], "an update is seen"
    reader_module.clear_caches()


def _reader(graph):
    reader = object.__new__(reader_module.SurveyDefinitionReader)
    reader.connect = lambda: None
    reader._governance_officer = SimpleNamespace(get_governance_action_process_graph=lambda guid, output_format: graph)
    return reader


def test_the_first_step_is_read_from_the_shape_egeria_answers_with():
    """Its properties are under `processStepProperties`. Read from anywhere else it is "", and a second first-step link
    would be sent for every survey (seen against a real Egeria before this command was ever used)."""
    first = {"element": {"elementHeader": {"guid": "g1"}, "processStepProperties": {"qualifiedName": STEP + "one"}}, "linkGUID": "x"}
    assert _reader({"elementGraph": {"firstProcessStep": first, "processStepLinks": [{"guard": "Any"}]}}).step_links("p") == (
        [{"guard": "Any"}], STEP + "one")
    assert _reader({"elementGraph": {"governanceActionProcess": {}}}).step_links("p") == ([], "")
    first["element"]["processStepProperties"] = {}
    with pytest.raises(reader_module.SurveyDefinitionReaderError, match="did not name the first step"):
        _reader({"elementGraph": {"firstProcessStep": first}}).step_links("p")


def test_every_kind_of_missing_command_has_words():
    for kind in set(update._KINDS.values()):
        plan = update.Plan(survey="S", display_name="S", blocks=[(kind, "x")], new_steps=["X"] if kind == "step" else [],
                           is_new=kind == "survey")
        assert plan.words().strip(), kind
