"""Regression test for a real bug found live 2026-09-06: RE's own JWT/Portal
secrets and JWT TTL were read straight from `os.environ`
(`resource_explorer/auth.py`'s `jwt_secret()`/`portal_secret()`/
`_jwt_ttl_hours()`), bypassing pydantic-settings entirely — the only
settings in the package that did. Every other setting goes through a
`BaseSettings` class declaring `env_file=_ENV_FILES` (see
`config.py`'s `_ENV_FILE_CONFIG` and its own comment about the same bug
shape happening twice already for GITHUB_TOKEN and friends), so a value
set only in `.env` was silently invisible to auth: no error, just a
fallback (another JWT secret, or Portal SSO silently and
wrongly reported "disabled"). Found on an install where the operator set
RE_JWT_SECRET in `.env`, restarted, and the log still said neither var
was set.

Fixed by giving auth.py its own `_AuthSecretsConfig(BaseSettings)` reusing
`config.py`'s `_ENV_FILE_CONFIG`, and combining `RE_*`/`TRELLIS_*` with a
plain `or` in Python (not `AliasChoices`) so RE-wins-over-TRELLIS stays an
explicit, source-independent precedence rather than something that could
flip depending on which var happened to be a real env var vs. a `.env`
entry — see `_AuthSecretsConfig`'s docstring for the full reasoning.
"""
from __future__ import annotations

import pytest

import resource_explorer.auth as auth


#: All five vars this module cares about. Written explicitly (blank unless a
#: test sets them) into every throwaway `.env` below — not just the ones a
#: given test's `contents` happen to mention.
_AUTH_ENV_KEYS = (
    "TRELLIS_KEY_DIR", "RE_JWT_SECRET", "TRELLIS_JWT_SECRET",
    "RE_PORTAL_SECRET", "TRELLIS_PORTAL_SECRET",
    "RE_JWT_TTL_HOURS",
)


def _write_env(tmp_path, monkeypatch, contents: str):
    """Same shape as test_config.py's `_write_env`, with one addition this
    module needs and that one didn't: every key in `_AUTH_ENV_KEYS` a test
    doesn't set is written out blank, not merely omitted.

    Two sources otherwise leak in and are unreachable via plain
    `monkeypatch.delenv`, because neither is a real process env var:
    conftest.py sets a REAL `RE_JWT_SECRET` (delenv handles that one), but
    the package's own `.env` (`_PACKAGE_ENV`, always loaded regardless of
    cwd, merged with — not replaced by — this throwaway one) carries real
    leftover values for `TRELLIS_JWT_SECRET` and `RE_PORTAL_SECRET` on this
    checkout. A later dotenv file only overrides a key it actually
    mentions, so a test that wants "RE_PORTAL_SECRET unset" has to say
    `RE_PORTAL_SECRET=` explicitly to blank out the package .env's real
    value — this helper does that for every key not otherwise given."""
    for key in _AUTH_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    given: dict[str, str] = {}
    for line in contents.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition("=")
        given[key.strip()] = value
    if "TRELLIS_KEY_DIR" not in given:          # a key made here is kept with the test, never in the developer's own folder
        monkeypatch.setenv("TRELLIS_KEY_DIR", str(tmp_path / "keys"))
    full = {key: given.get(key, "") for key in _AUTH_ENV_KEYS}
    env_file = tmp_path / ".env"
    env_file.write_text("\n".join(f"{k}={v}" for k, v in full.items()) + "\n")
    monkeypatch.chdir(tmp_path)
    return env_file


def _reset(monkeypatch):
    """Every test needs the cached settings and the key read from disk dropped, so that `.env` and env changes take effect."""
    from trellis_auth.kept_key import forget_kept_keys

    auth.reset_auth_secrets_cache()
    forget_kept_keys()


class TestJwtSecretReadsDotEnv:
    def test_re_jwt_secret_read_from_dotenv(self, tmp_path, monkeypatch):
        """The actual bug: RE_JWT_SECRET set only in .env used to be invisible."""
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_SECRET=from-dotenv-secret\n")
        assert auth.jwt_secret() == "from-dotenv-secret"

    def test_real_env_var_still_overrides_dotenv(self, tmp_path, monkeypatch):
        """Regression guard on the fix itself: pydantic-settings' documented
        precedence (real env > .env) must be preserved, matching every other
        setting in the package (test_config.py's equivalent test)."""
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_SECRET=from-dotenv\n")
        monkeypatch.setenv("RE_JWT_SECRET", "from-real-env")
        assert auth.jwt_secret() == "from-real-env"

    def test_re_jwt_secret_wins_over_trellis_jwt_secret(self, tmp_path, monkeypatch):
        """Both set in .env: RE_* must win, exactly as the raw os.environ
        version's `RE_JWT_SECRET or TRELLIS_JWT_SECRET` did."""
        _reset(monkeypatch)
        _write_env(
            tmp_path, monkeypatch,
            "RE_JWT_SECRET=re-wins\nTRELLIS_JWT_SECRET=trellis-loses\n",
        )
        assert auth.jwt_secret() == "re-wins"

    def test_trellis_jwt_secret_used_when_re_unset(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "TRELLIS_JWT_SECRET=trellis-only\n")
        assert auth.jwt_secret() == "trellis-only"

    @pytest.mark.parametrize("env", ["", "RE_JWT_SECRET=\nTRELLIS_JWT_SECRET=  \n"])
    def test_with_neither_set_re_keeps_a_key_of_its_own(self, tmp_path, monkeypatch, env):
        """An empty one counts as not set. Every process gets the same key, and TRELLIS_KEY_DIR is read from `.env` too."""
        from trellis_auth import kept_key

        _reset(monkeypatch)
        monkeypatch.delenv("TRELLIS_KEY_DIR", raising=False)
        _write_env(tmp_path, monkeypatch, env + f"TRELLIS_KEY_DIR={tmp_path / 'keys'}\n")
        got = auth.jwt_secret()
        assert got == (tmp_path / "keys" / "resource-explorer" / "sign-in.key").read_text().strip()
        kept_key.forget_kept_keys()                     # another process
        assert auth.jwt_secret() == got

    def test_the_web_and_the_agent_role_use_the_same_key(self, tmp_path, monkeypatch):
        from resource_explorer.a2a_auth import settings_from_env

        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_PORTAL_SECRET=portal-from-dotenv\n")
        settings = settings_from_env()
        assert settings.auth_configured and settings.jwt_secret == auth.auth_config().jwt_secret
        assert settings.portal_secret == "portal-from-dotenv"

    def test_a_key_that_cannot_be_kept_stops_the_start(self, tmp_path, monkeypatch):
        from trellis_auth.kept_key import KeyUnavailable

        _reset(monkeypatch)
        (tmp_path / "a-file").write_text("")
        _write_env(tmp_path, monkeypatch, f"TRELLIS_KEY_DIR={tmp_path / 'a-file'}\n")
        monkeypatch.delenv("TRELLIS_KEY_DIR", raising=False)
        with pytest.raises(KeyUnavailable, match="Set TRELLIS_JWT_SECRET"):
            auth.auth_config()


class TestPortalSecretReadsDotEnv:
    def test_re_portal_secret_read_from_dotenv(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_PORTAL_SECRET=portal-from-dotenv\n")
        assert auth.portal_secret() == "portal-from-dotenv"

    def test_re_portal_secret_wins_over_trellis_portal_secret(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(
            tmp_path, monkeypatch,
            "RE_PORTAL_SECRET=re-wins\nTRELLIS_PORTAL_SECRET=trellis-loses\n",
        )
        assert auth.portal_secret() == "re-wins"

    def test_trellis_portal_secret_used_when_re_unset(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "TRELLIS_PORTAL_SECRET=trellis-only\n")
        assert auth.portal_secret() == "trellis-only"

    def test_empty_string_when_neither_is_set(self, tmp_path, monkeypatch):
        """Not an error — Portal SSO is simply disabled (the tile shows
        'Not configured' rather than erroring; see .env.example)."""
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "")
        assert auth.portal_secret() == ""

    def test_real_env_var_still_overrides_dotenv(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_PORTAL_SECRET=from-dotenv\n")
        monkeypatch.setenv("RE_PORTAL_SECRET", "from-real-env")
        assert auth.portal_secret() == "from-real-env"


class TestJwtTtlHoursReadsDotEnv:
    def test_ttl_read_from_dotenv(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_TTL_HOURS=12\n")
        assert auth._jwt_ttl_hours() == 12

    def test_ttl_defaults_to_eight_when_unset(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "")
        assert auth._jwt_ttl_hours() == 8

    def test_ttl_clamps_to_minimum_one(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_TTL_HOURS=0\n")
        assert auth._jwt_ttl_hours() == 1

        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_TTL_HOURS=-5\n")
        assert auth._jwt_ttl_hours() == 1

    def test_non_integer_ttl_falls_back_to_eight_rather_than_raising(self, tmp_path, monkeypatch):
        """A malformed value must degrade gracefully, not take down auth
        (and therefore the whole app) at request time."""
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_TTL_HOURS=not-a-number\n")
        assert auth._jwt_ttl_hours() == 8

    def test_real_env_var_still_overrides_dotenv(self, tmp_path, monkeypatch):
        _reset(monkeypatch)
        _write_env(tmp_path, monkeypatch, "RE_JWT_TTL_HOURS=4\n")
        monkeypatch.setenv("RE_JWT_TTL_HOURS", "24")
        assert auth._jwt_ttl_hours() == 24
