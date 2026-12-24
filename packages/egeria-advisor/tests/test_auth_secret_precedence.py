"""EA's JWT and Portal secrets must honour the workspace-wide TRELLIS_* names.

The trellis compose overlay
(egeria-workspaces-fs compose-configs/optional-associated-runtimes/trellis)
sets TRELLIS_JWT_SECRET on all three services, with a comment stating why:
a session minted by one container has to stay valid in another.

Until 2026-09-06 EA read only ADVISOR_JWT_SECRET, so it never saw that
variable.
Nothing errored; sessions simply stopped being portable, and on the reference
dev box .env carried a TRELLIS_JWT_SECRET that nothing consumed.

These pin the precedence rather than the values: ADVISOR_* wins, TRELLIS_* is
the shared fallback, and a key EA keeps itself is last. Same order as
resource_explorer/auth.py's RE_* / TRELLIS_* pair.
"""
from __future__ import annotations

import pytest
from trellis_auth import kept_key

import advisor.auth as auth


def _clear(monkeypatch):
    for k in ("ADVISOR_JWT_SECRET", "TRELLIS_JWT_SECRET",
              "ADVISOR_PORTAL_SECRET", "TRELLIS_PORTAL_SECRET"):
        monkeypatch.delenv(k, raising=False)
    # advisor.yaml is a real file on disk and is the layer *below* the env
    # vars; blank it so these test the env precedence and not the shipped yaml.
    monkeypatch.setattr(auth, "_auth_cfg", lambda: {})
    kept_key.forget_kept_keys()


class TestJwtSecret:
    def test_advisor_name_wins(self, monkeypatch):
        _clear(monkeypatch)
        monkeypatch.setenv("ADVISOR_JWT_SECRET", "from-advisor")
        monkeypatch.setenv("TRELLIS_JWT_SECRET", "from-trellis")
        assert auth._jwt_secret() == "from-advisor"

    def test_trellis_name_is_the_shared_fallback(self, monkeypatch):
        """The regression this file exists for: with only the workspace-wide
        name set -- which is exactly what the compose overlay provides -- EA
        must use it rather than a key of its own."""
        _clear(monkeypatch)
        monkeypatch.setenv("TRELLIS_JWT_SECRET", "from-trellis")
        assert auth._jwt_secret() == "from-trellis"

    @pytest.mark.parametrize("empty", [None, "", "  "])
    def test_with_none_set_advisor_keeps_a_key_of_its_own(self, monkeypatch, tmp_path, empty):
        """An empty one counts as not set. Every process gets the same key."""
        _clear(monkeypatch)
        if empty is not None:
            monkeypatch.setenv("ADVISOR_JWT_SECRET", empty)
            monkeypatch.setenv("TRELLIS_JWT_SECRET", empty)
        monkeypatch.setenv("TRELLIS_KEY_DIR", str(tmp_path))
        got = auth._base_config().jwt_secret
        assert got == (tmp_path / "egeria-advisor" / "sign-in.key").read_text().strip()
        kept_key.forget_kept_keys()                     # another process
        assert auth._jwt_secret() == got

    def test_a_key_that_cannot_be_kept_stops_the_start(self, monkeypatch, tmp_path):
        _clear(monkeypatch)
        (tmp_path / "a-file").write_text("")
        monkeypatch.setenv("TRELLIS_KEY_DIR", str(tmp_path / "a-file"))
        with pytest.raises(kept_key.KeyUnavailable, match="Set TRELLIS_JWT_SECRET"):
            auth._base_config()


class TestPortalSecret:
    def test_advisor_name_wins(self, monkeypatch):
        _clear(monkeypatch)
        monkeypatch.setenv("ADVISOR_PORTAL_SECRET", "from-advisor")
        monkeypatch.setenv("TRELLIS_PORTAL_SECRET", "from-trellis")
        assert auth._portal_secret() == "from-advisor"

    def test_trellis_name_is_the_shared_fallback(self, monkeypatch):
        _clear(monkeypatch)
        monkeypatch.setenv("TRELLIS_PORTAL_SECRET", "from-trellis")
        assert auth._portal_secret() == "from-trellis"

    def test_empty_when_neither_set_so_portal_sso_is_off_not_broken(self, monkeypatch):
        """Absence must stay absence here: an unset Portal secret disables the
        handoff, and must never resolve to some derived value that would make
        a mismatched token look merely invalid."""
        _clear(monkeypatch)
        assert auth._portal_secret() == ""
