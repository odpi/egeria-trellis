"""DVA byte identity: a database whose columns carry data-class matches but NO verdict renders the bytes main c26d4478
rendered, on every database answer that shows a column's data-class match. DVA adds its own route (GET /review) and a
list the Structure tab draws only when a match is proposed; neither may change what the existing answers say.

Record mode is the absence of `fixtures/dva_bytes_base_c26d4478.json`: run on the base, the test writes the recording to
the system temp folder (never into the working tree) and skips, naming it; that file is then copied in as the fixture.
With it present, the test compares byte for byte. (The D-107-13 pattern, tests/test_d107_13_bytes_unchanged.py.)

Host-independent (the #1142 CI lesson): the render is checked to hold no value of `socket.gethostname()`; the test also
runs as if on another host (`other_host`: `socket.gethostname` replaced for the whole test) and as if on a later day
(`other_day`), and must pass the same way. Resource Explorer's clock is frozen while the answers render (DAY, or
FROZEN_DAY for other_day), and that one instant, in the forms the render writes it, is replaced by `<NOW>`: the
survey-results answer stamps the time it was derived. Nothing else is normalised.

The recording was updated twice since: for the "Engine and Version" analysis (its card, and the question it answers), and for
the card of "Glossary Term Suggestions".
"""
from __future__ import annotations

import json
import socket
import tempfile
from pathlib import Path

import pytest

from tests.test_d107_13_bytes_unchanged import _freeze_re_clock

pytestmark = pytest.mark.usefixtures("signed_in_caller")

EXPECTED = Path(__file__).parent / "fixtures" / "dva_bytes_base_c26d4478.json"
SURVEYED = "2026-11-30T10:00:00"
#: Resource Explorer's clock while the answers render: one day for this_host and other_host, a later one for other_day.
DAY = "2026-12-01T12:00:00+00:00"
FROZEN_DAY = "2027-03-15T12:00:00+00:00"
OTHER_HOST = "ci-runner-not-this-mac"
ANSWERS = ("survey-results", "survey-results/boards", "schema-inventory-tree", "questions")


def _match(column, verdict, guid="", qn="", name=""):
    return {"schema_name": "sales", "table_name": "customers", "column_name": column, "question": "data_class_match",
            "verdict": verdict, "established": verdict in ("matched", "no_match"), "confidence": 97 if guid else 0,
            "matched_guid": guid, "matched_qualified_name": qn, "matched_display_name": name,
            "matched_element_is_draft": False, "sampled_conformance": 0.99 if guid else None, "value_coverage": None,
            "privacy_relevant": column == "email", "not_established_reason": "", "statement": "",
            "detail_json": {"evidence": "value_pattern" if guid else ""}, "sample_json": None, "state": "measured"}


def _now_free(text: str, now: str) -> str:
    """`text` with the frozen render instant replaced by `<NOW>`, in each form it is written (aware, naive, seconds)."""
    import datetime as _dt

    t = _dt.datetime.fromisoformat(now)
    naive = t.replace(tzinfo=None)
    for form in (t.isoformat(), naive.isoformat(), naive.isoformat(timespec="seconds"), t.isoformat().replace("+00:00", "Z")):
        text = text.replace(form, "<NOW>")
    return text


@pytest.fixture(params=["this_host", "other_host", "other_day"])
def rendered(request, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import DatabaseEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    if request.param == "other_host":
        monkeypatch.setattr(socket, "gethostname", lambda: OTHER_HOST)
    registry = ProjectRegistry(db_path=str(tmp_path / "bytes.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="bytes-tester")
    registry.register_database(DatabaseEntity(
        slug="shop", display_name="Shop", db_type="postgresql", host="dbhost", port=5432, database_name="shop",
        egeria_asset_guid="db-guid", registered_at="2026-11-01T09:00:00"))
    registry.write_detail_rows("database_tables", "shop", SURVEYED, rows=[
        {"schema_name": "sales", "table_name": "customers", "table_type": "BASE TABLE", "row_count": 5,
         "size_bytes": 1, "state": "measured"}])
    registry.write_detail_rows("database_columns", "shop", SURVEYED, rows=[
        {"schema_name": "sales", "table_name": "customers", "column_name": n, "ordinal_position": i,
         "data_type": "text", "base_type": "text", "is_nullable": 1, "is_primary_key": 0, "foreign_key_json": None,
         "description": "", "state": "measured"} for i, n in enumerate(("id", "email", "phone"), 1)])
    registry.write_detail_rows("database_column_matches", "shop", SURVEYED, rows=[
        _match("id", "no_match"),
        _match("email", "matched", "dc-email", "DataClass::Email", "Email Address"),
        _match("phone", "partial_match", "dc-phone", "DataClass::Phone", "Phone Number")])
    headers = {"Authorization": "Bearer " + create_access_token(user_id="bytes-tester", egeria_token="tok")}
    client = TestClient(app)
    now = FROZEN_DAY if request.param == "other_day" else DAY
    _freeze_re_clock(monkeypatch, now)
    out = {}
    for name in ANSWERS:
        r = client.get(f"/api/databases/shop/{name}", headers=headers)
        assert r.status_code == 200, (name, r.text)
        out[name] = _now_free(r.content.decode(), now)
    for name, text in out.items():
        for host in {socket.gethostname(), OTHER_HOST}:
            assert host not in text, (name, "a host name in the render")
    return out


def test_columns_with_matches_and_no_verdict_render_the_bytes_main_rendered(rendered):
    if not EXPECTED.exists():
        recorded = Path(tempfile.gettempdir()) / EXPECTED.name
        recorded.write_text(json.dumps(rendered, indent=1, sort_keys=True) + "\n")
        pytest.skip(f"recorded {recorded} ({len(rendered)} answers): this is the base run")
    expected = json.loads(EXPECTED.read_text())
    assert sorted(rendered) == sorted(expected)
    for key, base in expected.items():
        assert rendered[key] == base, key
