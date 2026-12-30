"""`resource-explorer repair owner-logins`: lists by default, adds a login only where RE can show that it wrote the
owner, and says why it left every other owner alone."""
from __future__ import annotations

import pytest
from pyegeria.core._server_client import LIST_REQUEST_RECORD

from resource_explorer import owner_logins as ol
from resource_explorer.registry import Project, ProjectRegistry
from tests.test_owner_logins import (  # noqa: F401 - `people` is a fixture
    DANA,
    TEAM,
    Egeria,
    element,
    people,
)


class Catalogue(Egeria):
    """The Egeria above, with the find the repair uses, served in pages. As Egeria does, it cuts a page first and
    then drops the elements in `hidden`. pyegeria gives "No elements found" both for a page emptied that way and for
    the end, and notes which it was."""

    platform_url = "https://catalogue.test"
    version = "6.4-SNAPSHOT"                     # from 6.3, "no more" means the end

    def __init__(self, by_type):
        super().__init__(*(e for es in by_type.values() for e in es))
        self.by_type, self.finds, self.down, self.hidden = by_type, [], set(), set()

    def get_platform_origin(self):
        return {"version": self.version}

    def find_metadata_elements(self, body):
        kind, start, size = body["metadataElementTypeName"], body["startFrom"], body["pageSize"]
        assert body["matchClassifications"]["conditions"] == [{"name": "Ownership"}]
        self.finds.append((kind, start))
        if kind in self.down:
            raise RuntimeError("500")
        page = [e["elementGUID"] for e in self.by_type.get(kind, [])][start:start + size]
        seen = [self.elements[g] for g in page if g not in self.hidden]
        if (sent := LIST_REQUEST_RECORD.get()) is not None:
            sent["page"] = "rows" if seen else "empty" if page else "null"
        return seen or "No elements found"


@pytest.fixture(autouse=True)
def _platform_asked_afresh(monkeypatch):
    monkeypatch.setattr("pyegeria.core.paging._GATE_CACHE", {})


@pytest.fixture
def quickstart(tmp_path):
    from resource_explorer.catalogue_commit import P_OWNER_WRITTEN
    from resource_explorer.registry import DatabaseEntity

    registry = ProjectRegistry(db_path=str(tmp_path / "q.db"))
    registry.add(Project(slug="p", display_name="P", github_url="https://github.com/x/p", description=""))
    registry.set_egeria_asset_guid("p", "repo")
    registry.append_catalogue_commit_proof("p", proof="report_published", node_kind="repo_report",
                                           element_guid="repo-report", target_guid="repo", recorded_by="dana")
    registry.register_database(DatabaseEntity(slug="db", display_name="Shop", db_type="postgresql", host="h", port=1,
                                              database_name="shop"))
    registry.append_catalogue_commit_proof("db", proof=P_OWNER_WRITTEN, node_kind="database", element_guid="database",
                                           recorded_by="erin", detail=TEAM)
    return registry, Catalogue({
        "SourceControlLibrary": [element(DANA, guid="repo", name="p")],
        "Database": [element(TEAM, guid="database", name="shop")],
        "SoftwareServer": [element(DANA, guid="server", asked_by="dana")],
        "DeployedDatabaseSchema": [element({**DANA, "userIds": ["x"]}, guid="s1"), element(TEAM, guid="s2")],
        "SurveyReport": [element(DANA, guid="report", asked_by="dana"), element(DANA, guid="repo-report")],
        "SolutionComponent": [element(DANA, guid="component", asked_by="gone")],
        "SolutionBlueprint": [element(DANA, guid="blueprint", asked_by="dana")],
        "SolutionPort": [element(DANA, guid="port", asked_by="dana")]})


def _repair(quickstart, **kw):
    from resource_explorer.workflows.owner_login_repair import repair_owner_logins

    registry, e = quickstart
    said: list[str] = []
    kw = {"apply": False, **kw}
    return repair_owner_logins(say=said.append, registry=registry, reader=e, writer=e, **kw), "\n".join(said)


def test_the_repair_lists_by_default_and_writes_nothing(quickstart):
    code, said = _repair(quickstart)
    assert code == 0 and quickstart[1].written == []
    assert "repository p (repo), owner Person::dana: add login dana · " + ol.BY_PUBLISHER in said
    assert "database shop (database), owner Data Team: add login erin · " + ol.BY_RECORD in said
    assert f"(s1), owner Person::dana: not changed · {ol.HAS_LOGINS}" in said
    assert f"(s2), owner Data Team: not changed · {ol.NO_EVIDENCE}" in said
    assert "(component): could not be checked · profile lookup failed: 500" in said
    assert "(repo-report), owner Person::dana: add login dana · " + ol.BY_PUBLISHER in said
    assert "10 elements with an owner" in said and "Nothing was changed" in said and "--apply" in said
    assert f"  schema: 1 not changed · {ol.HAS_LOGINS}" in said


def test_apply_adds_each_login_once_and_keeps_the_owner_shown(quickstart):
    from resource_explorer.catalogue_commit import owner_written

    registry, e = quickstart
    code, said = _repair(quickstart, apply=True)
    assert code == 0 and "7 of 7 owners given their login in Egeria" in said
    assert dict(e.written) == {**{g: {**DANA, "userIds": ["dana"]} for g in ("repo", "repo-report", "server", "report", "blueprint", "port")},
                               "database": {**TEAM, "userIds": ["erin"]}}
    assert owner_written(registry, "db", "database") == {**TEAM, "userIds": ["erin"]}      # a signed owner can replace it
    [row] = [a for a in registry.list_activity() if a["entity_slug"] == "owners"]
    assert row["status"] == "ok"
    code, said = _repair(quickstart, apply=True)
    assert code == 0 and len(e.written) == 7


def test_only_the_elements_named_are_looked_at(quickstart):
    code, said = _repair(quickstart, apply=True, only=["report", "nothing"])
    assert code == 0 and [g for g, _ in quickstart[1].written] == ["report"]
    assert "1 element with an owner" in said and "nothing: not found" in said


def test_an_owner_changed_while_it_runs_is_left_alone_and_a_refusal_is_said(quickstart):
    registry, e = quickstart
    real = e.get_metadata_element_by_guid
    e.get_metadata_element_by_guid = lambda guid, *a, **k: element(TEAM, guid=guid) if guid == "report" else real(guid)
    code, said = _repair(quickstart, apply=True, only=["report"])
    assert code == 1 and e.written == [] and "left alone: it changed while this ran" in said
    e.refuse = True
    code, said = _repair(quickstart, apply=True, only=["port"])
    assert code == 1 and "not added: RuntimeError: 403 not authorized" in said


def test_a_kind_that_cannot_be_read_is_said_and_the_rest_is_listed(quickstart):
    quickstart[1].down = {"SurveyReport"}
    code, said = _repair(quickstart)
    assert code == 1 and "survey report: Egeria could not be read: 500" in said and "repository p" in said
    assert "At least 8 elements with an owner · the list may be incomplete" in said


def test_more_than_one_page_is_read(quickstart, monkeypatch):
    monkeypatch.setattr("resource_explorer.workflows.owner_login_repair.PAGE", 1)
    code, said = _repair(quickstart)
    assert "10 elements with an owner" in said and ("DeployedDatabaseSchema", 1) in quickstart[1].finds


def _seven_schemas(quickstart, monkeypatch, hidden):
    monkeypatch.setattr("resource_explorer.workflows.owner_login_repair.PAGE", 2)
    e = Catalogue({"DeployedDatabaseSchema": [element(DANA, guid=f"s{n}", asked_by="dana") for n in range(1, 8)]})
    e.hidden = hidden
    return quickstart[0], e


@pytest.mark.parametrize("hidden", [{"s1"}, {"s3", "s4"}, {"s1", "s2"}, {"s1", "s2", "s3", "s4", "s5", "s6"}],
                         ids=["a short page, then a full one", "an empty page in the middle", "an empty first page",
                              "only the last page has any"])
def test_a_short_or_empty_page_is_not_the_end(quickstart, monkeypatch, hidden):
    code, said = _repair(_seven_schemas(quickstart, monkeypatch, hidden))
    assert code == 0 and "incomplete" not in said
    assert [f"s{n}" for n in range(1, 8) if f"(s{n})" in said] == sorted({f"s{n}" for n in range(1, 8)} - hidden)
    assert said.count("add login dana") == 7 - len(hidden)
    assert f"\n{7 - len(hidden)} element" in said and "At least" not in said


@pytest.mark.parametrize("why", ["Egeria's 'no more' is not proof", "too much was filtered out"])
def test_an_end_that_cannot_be_confirmed_gives_no_totals_and_no_success(quickstart, monkeypatch, why):
    registry, e = _seven_schemas(quickstart, monkeypatch, {"s3", "s4", "s5", "s6"})
    if why.startswith("Egeria"):
        e.version, found = "6.2", 3
    else:
        monkeypatch.setattr("resource_explorer.workflows.owner_login_repair.MAX_EMPTY_ROWS", 4)
        found = 2
    code, said = _repair((registry, e), only=[])
    assert code == 1 and "schema: the list may be incomplete: " in said
    assert f"At least {found} elements with an owner · the list may be incomplete, so these are not totals" in said
    code, said = _repair((registry, e), only=["s9"])
    assert code == 1 and "s9: not found among the elements this covers that have an owner; the list may be incomplete" in said
    code, said = _repair((registry, e), apply=True)
    assert code == 1 and len(e.written) == found                        # what was found is still put right
    assert f"{found} of {found} owners given their login in Egeria · the list may be incomplete" in said
    [row] = [a for a in registry.list_activity() if a["entity_slug"] == "owners"]
    assert row["status"] == "error" and "the list may be incomplete" in row["summary"]


def test_the_command_lists_unless_told_to_apply(monkeypatch):
    from typer.testing import CliRunner

    from resource_explorer.cli.main import app

    seen = []
    monkeypatch.setattr("resource_explorer.workflows.owner_login_repair.repair_owner_logins",
                        lambda **kw: seen.append((kw["apply"], list(kw["only"]))) or 0)
    run = CliRunner().invoke
    assert run(app, ["repair", "owner-logins"]).exit_code == 0
    assert run(app, ["repair", "owner-logins", "--apply", "--element", "a", "--element", "b"]).exit_code == 0
    assert seen == [(False, []), (True, ["a", "b"])]
