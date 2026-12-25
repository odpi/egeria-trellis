"""The file system page could stop Resource Explorer: the inventory's reader asked for the newest walk's view, the view
counted the chosen measures its report lacks, that read every measure, and one of them is the inventory. It needs a file
system Egeria's survey leads with a published walk beside it. The loop ended only at Python's recursion limit, was caught, and
began again at the next analysis; errors at that limit inside the connection pool lost its places for good."""
from __future__ import annotations

import pytest

from resource_explorer import folder_survey_view, publish_table
from resource_explorer.facts import FactLayer, ReaderReadsItself
from resource_explorer.surveyors.filesystem import survey_definition_adapter as adapter
from tests.test_files2_reach_fork_folder_survey import registry  # noqa: F401 - fixture reused
from tests.test_files_review_defects_f39_w20 import _egeria_led_survey

AT = "2099-01-01T00:00:00"


class ReadItself(BaseException):
    """Not an Exception, so nothing on the way catches it and the test ends at once instead of looping."""


@pytest.fixture
def published_beside_egeria(registry, tmp_path, monkeypatch):  # noqa: F811
    _egeria_led_survey(registry, tmp_path)
    walk = {"surveyed_at": AT, "walk_extensions": {"run_id": AT, "led_by": "egeria", "folders": {"deepest_folder_depth": 7}}}
    registry.add_filesystem_survey("lake", AT, walk, source="walk-extensions")
    registry.add_filesystem_survey("lake", AT, {**walk, "published_to_egeria": {"at": AT}}, source="egeria-published",
                                   egeria_report_guid="report-1")
    real, depth = adapter._egeria_led_inventory, [0]

    def counted(reg, slug):
        depth[0] += 1
        try:
            if depth[0] > 2:
                raise ReadItself
            return real(reg, slug)
        finally:
            depth[0] -= 1

    monkeypatch.setattr(adapter, "_egeria_led_inventory", counted)
    return registry


def test_the_inventory_is_read_without_reading_itself(published_beside_egeria):
    out = adapter._filesystem_inventory_results(published_beside_egeria, "lake")
    assert out["file_count"] == 134
    assert out["walk_beside"]["deepest_folder_depth"] == 7 and out["walk_beside"]["surveyed_at"] == AT


def test_its_card_line_and_the_walks_view_end_too(published_beside_egeria):
    assert "134 files" in adapter._filesystem_inventory_headline(published_beside_egeria, "lake")["label"]
    view = folder_survey_view.extensions_view(published_beside_egeria, "lake")
    assert view["report_guid"] == "report-1" and isinstance(view["measures_pending"], int)


def test_every_file_system_reader_ends(published_beside_egeria):
    for row in publish_table.build_rows(published_beside_egeria, "filesystem", "lake", ask=False)["rows"]:
        assert "reads itself" not in str(row.get("why_not") or "")


def test_a_reader_that_reads_itself_is_stopped_and_said_in_the_log(registry, caplog):  # noqa: F811
    layer, turns = FactLayer(registry, resource_type="filesystem"), []

    def reader(reg, slug):
        turns.append(slug)
        return FactLayer(reg, resource_type="filesystem")._read_results(slug, "loop", (reader,))

    with pytest.raises(ReaderReadsItself):
        layer._read_results("lake", "loop", (reader,))
    assert turns == ["lake"] and "the results reader of loop reads itself" in caplog.text
    assert layer._read_results("lake", "loop", (lambda reg, slug: {"n": 1},)) == {"n": 1}, "and the next read is not refused"


def test_the_recursion_limit_is_never_read_as_nothing_pending(registry, monkeypatch):  # noqa: F811
    def deep(*a, **k):
        raise RecursionError

    monkeypatch.setattr(publish_table, "pending_for_report", deep)
    with pytest.raises(RecursionError):
        folder_survey_view._measures_pending(registry, "lake", "report-1")
    layer = type("L", (), {"fact": deep})()
    with pytest.raises(RecursionError):
        publish_table._fact(layer, "lake", "filesystem_inventory")
