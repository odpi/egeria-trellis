"""RE layout L4's routes: the card's read writes nothing, the press writes only what it says, and every refusal
comes before any write. Egeria is the in-memory fake of test_layout_publish behind the gateway; any real Egeria client
is a tripwire. Names are SYNTHETIC."""
from __future__ import annotations

import pytest

from resource_explorer import layout_publish as lp
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from tests.test_layout_publish import FakeEgeria

SLUG = "trial-fs"
FOLDER = "folder-guid-1"
BASE = f"/api/filesystems/{SLUG}"


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "l4.db"))
    r.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Trial", local_mount_point=str(tmp_path / "mnt"),
                                           egeria_asset_guid=FOLDER))
    return r


@pytest.fixture
def egeria(monkeypatch):
    import pyegeria

    def boom(*a, **k):
        raise AssertionError("a real Egeria client was built")

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(pyegeria, "MetadataExpert", boom, raising=False)
    eg = FakeEgeria()
    monkeypatch.setattr(lp, "egeria_gateway", lambda identity=None: eg)
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._layout_folder_zones", lambda guid, reader=None: [])
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._layout_publish_blocked", lambda registry, fs: "")
    return eg


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="l4-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="l4-tester", egeria_token="tok")}
    return TestClient(app), headers


def _choose(registry, *ids):
    from resource_explorer import layout_profile_choice as lpc

    lpc.save(registry, SLUG, list(ids), author="l4-tester")


@pytest.mark.usefixtures("signed_in_caller")
def test_the_card_read_writes_nothing_and_says_each_profiles_state(api, registry, egeria):
    client, _ = api
    _choose(registry, "cae-sweep", "bids-dataset", "code-repo")
    r = client.get(f"{BASE}/layout-publish")
    assert r.status_code == 200 and egeria.writes == []
    rows = {p["profile_id"]: p for p in r.json()["profiles"]}
    assert rows["cae-sweep"]["state"] == lp.NOT_PUBLISHED and rows["cae-sweep"]["not_carried"]
    will = rows["cae-sweep"]["will_write"]
    assert will["layout"].startswith("TrellisRE::DirectorySchemaType::cae-sweep::") and will["segments"] == lp.prepare("cae-sweep", profile_zones=[]).segment_count()
    assert will["layout_zones"] == [] and will["rule_zones"] == [] and set(will["rules"]) == set(lp.MODES)
    assert rows["bids-dataset"]["state"] == lp.NOT_PUBLISHABLE and rows["bids-dataset"]["kind"] == lp.REFUSED
    assert rows["code-repo"]["state"] == lp.NOT_PUBLISHABLE and rows["code-repo"]["words"] == lp.EMPTY_WORDS


@pytest.mark.usefixtures("signed_in_caller")
def test_a_layout_that_does_not_start_here_is_warned_about_and_can_still_be_published(api, registry, egeria):
    client, headers = api
    _choose(registry, "cae-sweep")
    assert "warning" not in client.get(f"{BASE}/layout-publish").json()["profiles"][0]
    registry.record_layout_findings_run(SLUG, "r1", [{"profile_id": "cae-sweep", "state": "not_here"}])
    (row,) = client.get(f"{BASE}/layout-publish").json()["profiles"]
    assert "doesn't start at this folder" in row["warning"] and row["state"] == lp.NOT_PUBLISHED and egeria.writes == []
    r = client.post(f"{BASE}/layout-publish", json={"profile_id": "cae-sweep", "mode": "advisory"}, headers=headers)
    assert r.status_code == 200 and r.json()["state"] == "published", r.text


@pytest.mark.usefixtures("signed_in_caller")
def test_the_press_publishes_once_records_who_and_logs_it(api, registry, egeria):
    client, headers = api
    _choose(registry, "cae-sweep")
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "cae-sweep", "mode": "enforced"})
    assert r.status_code == 200 and r.json()["state"] == lp.PUBLISHED
    first = len(egeria.writes)
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "cae-sweep", "mode": "enforced"})
    assert r.status_code == 200 and len(egeria.writes) == first, "a second press creates nothing"
    assert lp.last_records(registry, SLUG)["cae-sweep"]["author"] == "l4-tester"
    row = client.get(f"{BASE}/layout-publish").json()["profiles"][0]
    assert row["state"] == lp.PUBLISHED and row["mode"] == "enforced"
    r = client.post(f"{BASE}/layout-withdraw", headers=headers, json={"profile_id": "cae-sweep"})
    assert r.status_code == 200 and r.json()["state"] == lp.WITHDRAWN
    assert client.get(f"{BASE}/layout-publish").json()["profiles"][0]["state"] == lp.WITHDRAWN


@pytest.mark.usefixtures("signed_in_caller")
def test_refusals_come_before_any_write(api, registry, egeria, monkeypatch):
    client, headers = api
    _choose(registry, "cae-sweep", "bids-dataset")
    post = lambda **b: client.post(f"{BASE}/layout-publish", headers=headers, json=b)
    assert post(profile_id="fea-sweep").status_code == 400, "not chosen"
    assert post(profile_id="cae-sweep", mode="strict").status_code == 400
    r = post(profile_id="bids-dataset")
    assert r.status_code == 422 and r.json()["detail"]["kind"] == lp.REFUSED
    assert client.post(f"{BASE}/layout-publish", json={"profile_id": "cae-sweep"}).status_code == 401
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._layout_folder_zones",
                        lambda guid, reader=None: ["bare-zone"])
    monkeypatch.setattr("resource_explorer.zone_access.EgeriaAccessReader.control", lambda self, z: None)
    r = post(profile_id="cae-sweep")
    assert r.status_code == 403 and "survey engine" in r.json()["detail"]
    assert egeria.writes == []


@pytest.mark.usefixtures("signed_in_caller")
def test_a_folder_egeria_cannot_check_is_refused_in_1219s_words(api, registry, monkeypatch):
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer.native_survey_run import FS_NEEDS_ROOT_ASSET
    from resource_explorer.web.routes import filesystems

    client, headers = api
    bare = "trial-fs-no-asset"      # never attached to Egeria
    registry.register_filesystem(FileSystemEntity(slug=bare, display_name="Bare", local_mount_point="/nowhere"))
    lpc.save(registry, bare, ["cae-sweep"], author="l4-tester")
    monkeypatch.setattr(lp, "egeria_gateway", lambda identity=None: pytest.fail("nothing may be read or written"))
    monkeypatch.setattr("resource_explorer.lab_mode.is_lab", lambda fs, registry=None: False)
    monkeypatch.setattr("resource_explorer.native_survey_run.folder_survey_re_led_words", lambda fork: "")
    assert filesystems._layout_publish_blocked(registry, registry.get_filesystem(bare)) == FS_NEEDS_ROOT_ASSET
    r = client.post(f"/api/filesystems/{bare}/layout-publish", headers=headers, json={"profile_id": "cae-sweep"})
    assert r.status_code == 409 and r.json()["detail"] == FS_NEEDS_ROOT_ASSET
    body = client.get(f"/api/filesystems/{bare}/layout-publish").json()
    assert body["blocked"] == FS_NEEDS_ROOT_ASSET and body["profiles"][0]["state"] == lp.NOT_PUBLISHED


def _reach(monkeypatch, state):
    from resource_explorer import file_reach

    fork = file_reach.ForkState(state=state, sentence=f"the {state} sentence")
    monkeypatch.setattr("resource_explorer.file_reach.fork_for", lambda registry, fs: fork)


@pytest.fixture
def real_gate(monkeypatch):
    """The real refusals (the `egeria` fixture opens the publish one), outside Lab."""
    from resource_explorer.web.routes import filesystems

    real = filesystems._layout_publish_blocked
    monkeypatch.setattr("resource_explorer.lab_mode.is_lab", lambda fs, registry=None: False)
    return lambda: monkeypatch.setattr(filesystems, "_layout_publish_blocked", real)


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("state", ["egeria", "expected", "connection_broken", "mounts_unknown", "re_only", "egeria_cannot", "nobody",
                                   "remote", "remote_unreachable", "not_checked", "lab", "lab_unreadable", "undecided"])
def test_each_reach_against_publish_and_withdraw(real_gate, api, registry, egeria, monkeypatch, state):
    """Publish goes only where the reach shows Egeria reading the folder; Withdraw never asks."""
    client, headers = api
    _choose(registry, "cae-sweep")
    press = {"profile_id": "cae-sweep", "mode": "advisory"}
    assert client.post(f"{BASE}/layout-publish", json=press, headers=headers).json()["state"] == lp.PUBLISHED
    real_gate()
    _reach(monkeypatch, state)
    read = client.get(f"{BASE}/layout-publish").json()
    before = len(egeria.writes)
    r = client.post(f"{BASE}/layout-publish", json=press, headers=headers)
    if state in ("egeria", "expected", "connection_broken"):
        assert r.status_code == 200 and read["blocked"] == "" and read["profiles"][0]["will_write"]
    else:
        assert r.status_code == 409 and r.json()["detail"] == read["blocked"] != ""
        assert len(egeria.writes) == before and "will_write" not in read["profiles"][0]
    assert read["profiles"][0]["state"] == lp.PUBLISHED, "the card shows what is there, whatever the reach"
    r = client.post(f"{BASE}/layout-withdraw", headers=headers, json={"profile_id": "cae-sweep"})
    assert r.status_code == 200 and r.json()["state"] == lp.WITHDRAWN


@pytest.mark.usefixtures("signed_in_caller")
def test_lab_reads_and_withdraws_nothing(api, registry, egeria, monkeypatch):
    client, headers = api
    _choose(registry, "cae-sweep")
    monkeypatch.setattr("resource_explorer.lab_mode.is_lab", lambda fs, registry=None: True)
    monkeypatch.setattr(lp, "egeria_gateway", lambda identity=None: pytest.fail("nothing may be read or written"))
    assert client.get(f"{BASE}/layout-publish").status_code == 200
    assert client.post(f"{BASE}/layout-withdraw", headers=headers, json={"profile_id": "cae-sweep"}).status_code == 409


# ── after review: the card's press is queued, in the person's session ───────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_a_queued_press_checks_everything_first_then_queues_one_run_and_writes_nothing(api, registry, egeria, monkeypatch):
    from resource_explorer import filesystem_press

    client, headers = api
    _choose(registry, "cae-sweep", "bids-dataset")
    queued = []
    monkeypatch.setattr(filesystem_press, "enqueue", lambda registry, slug, press, **k: queued.append((slug, press, k))
                        or {"status": "started", "slug": slug, "press": press, "activity_id": "a-1", "run_id": "r-1"})
    r = client.post(f"{BASE}/layout-publish", headers=headers,
                    json={"profile_id": "cae-sweep", "mode": "enforced", "queued": True})
    assert r.status_code == 200 and r.json()["status"] == "started" and egeria.writes == []
    assert queued == [(SLUG, "layout-publish", {"extra": {"profile_id": "cae-sweep", "mode": "enforced"}})]
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "bids-dataset", "queued": True})
    assert r.status_code == 422 and len(queued) == 1, "a refusal is said at the press, never queued"


@pytest.mark.usefixtures("signed_in_caller")
def test_a_press_that_cannot_be_queued_here_runs_in_the_request(api, registry, egeria, monkeypatch):
    from resource_explorer import filesystem_press

    client, headers = api
    _choose(registry, "cae-sweep")
    monkeypatch.setattr(filesystem_press, "enqueue", lambda *a, **k: None)
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "cae-sweep", "queued": True})
    assert r.status_code == 200 and r.json()["state"] == lp.PUBLISHED


def test_the_queued_run_publishes_as_the_presser_and_says_its_progress(registry, egeria, monkeypatch):
    from resource_explorer import filesystem_press
    from resource_explorer.web.routes import filesystems

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    monkeypatch.setattr("resource_explorer.run_queue.requested_by", lambda: "l4-tester")
    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", lambda *a, **k: None)
    monkeypatch.setattr("resource_explorer.zone_access.EgeriaAccessReader.account",
                        lambda self, user: {"userId": user, "userAccountStatus": "AVAILABLE"})
    _choose(registry, "cae-sweep")
    target = {"slug": SLUG, "press": "layout-publish", "profile_id": "cae-sweep", "mode": "enforced"}
    assert filesystem_press.label(target) == "Publish layout to Egeria (cae-sweep, enforced)"
    req = filesystem_press._request_for("layout-publish", target)
    assert (req.profile_id, req.mode) == ("cae-sweep", "enforced")
    assert filesystem_press._route_function("layout-publish") is filesystems.queued_layout_publish
    said = []
    token = filesystem_press._progress.set(said.append)
    try:
        out = filesystems.queued_layout_publish(SLUG, req)
    finally:
        filesystem_press._progress.reset(token)
    assert out["state"] == lp.PUBLISHED and f"segments {(n := lp.prepare('cae-sweep', profile_zones=[]).segment_count())} of {n}" in said
    assert lp.last_records(registry, SLUG)["cae-sweep"]["author"] == "l4-tester"
    assert filesystems.queued_layout_publish.press_meta[2] is True


@pytest.mark.usefixtures("signed_in_caller")
def test_on_0583_a_specification_only_profile_is_offered_and_published_by_its_specification_names(api, registry, egeria):
    client, headers = api
    egeria.specification = True
    _choose(registry, "bids-dataset")
    (row,) = client.get(f"{BASE}/layout-publish").json()["profiles"]
    assert row["state"] == lp.NOT_PUBLISHED and egeria.writes == []
    will = row["will_write"]
    version = lp.prepare("bids-dataset", profile_zones=[]).version
    assert will["layout"] == f"DataFolderLayoutSpecification::bids-dataset::{version}" and will["segments"] > 0
    assert set(will["rules"]) == set(lp.MODES)
    assert will["rules"]["advisory"] == lp.specification_rule_qualified_name("bids-dataset", version, "advisory", [])
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "bids-dataset", "mode": "advisory"})
    assert r.status_code == 200 and r.json()["state"] == lp.PUBLISHED, r.text
    first = len(egeria.writes)
    r = client.post(f"{BASE}/layout-publish", headers=headers, json={"profile_id": "bids-dataset", "mode": "advisory"})
    assert r.status_code == 200 and len(egeria.writes) == first + 1, "a second press only re-reads the specification"
    assert [w[0] for w in egeria.writes[first:]] == ["publish_specification"]
    (row,) = client.get(f"{BASE}/layout-publish").json()["profiles"]
    assert row["state"] == lp.PUBLISHED and "will_write" in row


@pytest.mark.usefixtures("signed_in_caller")
def test_on_0583_will_write_names_the_specification_for_a_profile_both_models_can_say(api, registry, egeria):
    client, _ = api
    egeria.specification = True
    _choose(registry, "cae-sweep")
    (row,) = client.get(f"{BASE}/layout-publish").json()["profiles"]
    version = lp.prepare("cae-sweep", profile_zones=[]).version
    assert row["will_write"]["layout"] == f"DataFolderLayoutSpecification::cae-sweep::{version}"
    assert row["will_write"]["rules"]["advisory"] == lp.specification_rule_qualified_name("cae-sweep", version, "advisory", [])
    assert egeria.writes == []


@pytest.mark.usefixtures("signed_in_caller")
def test_a_row_that_could_not_be_read_still_gives_the_specifications_list(api, registry, egeria, monkeypatch):
    client, _ = api
    _choose(registry, "cae-sweep")

    def down(identity=None):
        raise RuntimeError("no answer")

    monkeypatch.setattr(lp, "egeria_gateway", down)
    (row,) = client.get(f"{BASE}/layout-publish").json()["profiles"]
    assert row["state"] == lp.UNREADABLE
    assert row["not_carried"] == lp.will_not_check(lp.prepare("cae-sweep", profile_zones=[]), None)
