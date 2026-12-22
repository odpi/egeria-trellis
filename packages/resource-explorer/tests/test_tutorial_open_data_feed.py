"""The tutorial's one-dataset feed (docs/tutorial/feeds/eurostat-leukaemia/data.json) reads through the DCAT-AP adapter as a portal: one row, the
licence stated and never judged as allowing commercial use, one CSV to profile. Offline: the feed is read from the tree."""
from __future__ import annotations

import json
from pathlib import Path

from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.dcat_ap import DcatApAdapter

FEED = Path(__file__).resolve().parents[1] / "docs/tutorial/feeds/eurostat-leukaemia/data.json"
URL = "https://raw.githubusercontent.com/odpi/egeria-trellis/main/packages/resource-explorer/docs/tutorial/feeds/eurostat-leukaemia/data.json"


class _Tree:
    def get_json(self, url, params=None, headers=None):
        assert url == URL, url
        return json.loads(FEED.read_text())


def test_the_feed_reads_as_a_portal_with_one_dataset():
    got = DcatApAdapter(URL, _Tree()).search("leukaemia", {}, 1)
    assert got["total"] == 1 and len(got["rows"]) == 1
    row = got["rows"][0]
    assert row["identifier"] == "eurostat-hlth_cd_asdr2-leukaemia-nl-ro-uk" and row["publisher"] == "Eurostat" and row["formats"] == ["CSV"]


def test_the_licence_is_eurostats_own_notice_and_commercial_use_is_not_claimed():
    row = DcatApAdapter(URL, _Tree()).describe("eurostat-hlth_cd_asdr2-leukaemia-nl-ro-uk")
    assert row["licence_id"].startswith("https://ec.europa.eu/eurostat/help/copyright-notice")
    assert row["licence"]["commercial"] == NOT_REPORTED


def test_the_one_download_is_eurostats_https_address():
    dists = DcatApAdapter(URL, _Tree()).distributions("eurostat-hlth_cd_asdr2-leukaemia-nl-ro-uk")
    assert [d["format"] for d in dists] == ["CSV"] and dists[0]["url"].startswith("https://ec.europa.eu/eurostat/api/")


def test_the_page_gives_the_address_the_feed_is_served_from():
    assert URL in (FEED.parent / "README.md").read_text()
