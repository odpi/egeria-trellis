"""When no sign-in key is set, the app makes one and keeps it."""
import os
import stat
import subprocess
import sys

import jwt
import pytest

from trellis_auth import AuthConfig, create_access_token, decode_token
from trellis_auth.kept_key import KeyUnavailable, forget_kept_keys, kept_key, key_path


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("TRELLIS_KEY_DIR", str(tmp_path / "keys"))
    forget_kept_keys()
    yield tmp_path / "keys"
    forget_kept_keys()


def _again(app="app"):
    forget_kept_keys()                                      # as a new process
    return kept_key(app)


def test_made_once_and_only_its_own_user_can_open_it(folder):
    key = kept_key("app")
    path = folder / "app" / "sign-in.key"
    assert len(key) == 64 and _again() == key == path.read_text().strip()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert os.listdir(path.parent) == ["sign-in.key"], "nothing left beside it"
    assert kept_key("other-app") != key


def test_two_new_installs_make_different_keys(folder, tmp_path, monkeypatch):
    first = kept_key("app")
    monkeypatch.setenv("TRELLIS_KEY_DIR", str(tmp_path / "another-install"))
    assert kept_key("app") != first


def test_processes_that_start_together_get_the_same_key(folder):
    code = "from trellis_auth.kept_key import kept_key; input(); print(kept_key('app'))"
    several = [subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(8)]
    for p in several:
        p.stdin.write("\n")
        p.stdin.flush()
    keys = {p.communicate()[0].strip() for p in several}
    assert keys == {_again()} and os.listdir(folder / "app") == ["sign-in.key"]


def test_a_process_that_loses_the_race_uses_the_other_ones_key(folder, monkeypatch):
    real = os.link

    def link(src, dst):
        monkeypatch.setattr(os, "link", real)
        kept_key("app")                                     # another process, between the look and the link
        forget_kept_keys()
        return real(src, dst)

    monkeypatch.setattr(os, "link", link)
    assert kept_key("app") == _again()


def _open_to_others(path):
    path.chmod(0o640)


def _not_a_key(path):
    path.write_text("")


def _a_link(path):
    path.rename(path.with_name("elsewhere"))
    path.symlink_to("elsewhere")


def _a_folder(path):
    path.unlink()
    path.mkdir()


def _unreadable(path):
    path.chmod(0)


@pytest.mark.parametrize("spoil", [_open_to_others, _not_a_key, _a_link, _a_folder, _unreadable])
def test_a_key_that_cannot_be_trusted_is_refused_and_never_replaced(folder, spoil):
    if spoil is _unreadable and os.geteuid() == 0:
        pytest.skip("root reads everything")
    kept_key("app")
    path = folder / "app" / "sign-in.key"
    spoil(path)
    before = path.lstat()
    with pytest.raises(KeyUnavailable, match="Set TRELLIS_JWT_SECRET to a value of your own"):
        _again()
    assert (path.lstat().st_ino, path.lstat().st_mode) == (before.st_ino, before.st_mode)


def test_another_users_file_is_refused(folder, monkeypatch):
    kept_key("app")
    monkeypatch.setattr(os, "geteuid", lambda: 12345678)
    with pytest.raises(KeyUnavailable, match="belongs to another user"):
        _again()


def test_a_folder_that_cannot_be_written_is_refused(folder):
    if os.geteuid() == 0:
        pytest.skip("root writes everywhere")
    folder.mkdir(mode=0o500)
    with pytest.raises(KeyUnavailable, match="TRELLIS_KEY_DIR"):
        kept_key("app")


def test_a_folder_that_depends_on_where_the_app_was_started_is_refused(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TRELLIS_KEY_DIR", "keys")
    with pytest.raises(KeyUnavailable, match="keys is not a full path"):
        kept_key("app")
    assert not (tmp_path / "keys").exists()


def test_without_the_variable_it_is_kept_beside_the_command_lines_session(monkeypatch, tmp_path):
    monkeypatch.delenv("TRELLIS_KEY_DIR")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert key_path("app") == tmp_path / "config" / "trellis" / "app" / "sign-in.key"


def test_a_session_signed_with_anything_else_is_refused(folder):
    config = AuthConfig(jwt_secret=kept_key("app"))
    assert decode_token(create_access_token("ann", "t", config), config)["sub"] == "ann"
    with pytest.raises(jwt.InvalidSignatureError):
        decode_token(create_access_token("ann", "t", AuthConfig(jwt_secret="0" * 64)), config)
