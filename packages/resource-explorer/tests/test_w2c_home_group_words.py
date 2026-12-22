"""W2c H4: every state Home's main button can be in, and that can need somebody, has a group of its own in the same words."""
from __future__ import annotations

import re
from pathlib import Path

import resource_explorer
from resource_explorer import start_summary as ss


def test_each_button_state_has_a_group_in_the_buttons_words():
    js = (Path(resource_explorer.__file__).parent / "web/static/next/start-groups.js").read_text(encoding="utf-8")
    block = re.search(r"const WORDS = \{(.*?)\};", js, re.S).group(1)
    words = dict(re.findall(r"(\w+): '([^']*)'", block))
    # Up to date needs nobody; an "attend" button is grouped by its own words.
    assert {s: w for s, w in ss.BUTTON_WORDS.items() if s not in ("up_to_date", ss.ATTEND)}.items() <= words.items()
