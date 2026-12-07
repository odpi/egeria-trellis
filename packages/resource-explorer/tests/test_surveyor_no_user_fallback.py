"""The surveyors and publishers choose no Egeria user of their own.

Who acts on Egeria is the identity a surveyor is given, else the signed-in person, else a declared RE job (RE's
service account, from config). A surveyor's `user_id` / `user_password` attributes are not used to sign in, so they
must not be filled from `EGERIA_USER` or a demo persona either: a later line that read them would silently act as,
or record, someone who never asked. And no script under RE keeps a password in its source.

Nothing here contacts Egeria: the client factory is replaced by a recorder.
"""
from __future__ import annotations

import ast
import pathlib
import secrets
import subprocess
import sys
from types import SimpleNamespace

import pytest

from resource_explorer import egeria_clients as ec
from resource_explorer.egeria_clients import (
    Daemon, DaemonReason, NoCallerIdentity, NoServiceAccount, acting_as,
)

PKG = pathlib.Path(__file__).resolve().parents[1]
SURVEYORS = PKG / "resource_explorer" / "surveyors"
SCRIPTS = PKG / "scripts"

#: Egeria's demo personas: none may be a surveyor's or a script's default user.
PERSONAS = {"erinoverview", "peterprofile", "garygeeke", "calliequartile", "tanyatidie", "faithbroker",
            "harrihopeful", "ivorpadlock", "juleskeeper", "sallycounter", "bobnitter", "lemmiestage"}

FALLBACK_MODULES = [
    "egeria_publisher.py", "egeria_reader.py", "survey_definition_reader.py",
    "arch_recovery/materializer.py", "arch_recovery/blueprint_materializer.py",
    "arch_recovery/port_materializer.py", "database/egeria_database_surveyor.py",
    "filesystem/egeria_filesystem_surveyor.py",
]
CREDENTIAL_SCRIPTS = ["create_measure_definitions.py", "arch-spike/measure_wire_multi_link.py"]


# ── static: no environment user, no persona, no password literal ─────────────────────────────

def _code_strings(tree: ast.AST) -> list[ast.Constant]:
    """String constants that are code, not docstrings."""
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docs.add(id(body[0].value))
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


@pytest.mark.parametrize("rel", FALLBACK_MODULES)
def test_no_surveyor_reads_egeria_user_or_names_a_persona(rel):
    tree = ast.parse((SURVEYORS / rel).read_text(encoding="utf-8"))
    env_reads = [n.lineno for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant)
                 and n.args[0].value in ("EGERIA_USER", "EGERIA_USER_PASSWORD", "EGERIA_PASSWORD")]
    assert env_reads == [], f"{rel} reads a pyegeria fallback variable at line(s) {env_reads}"
    personas = [(n.lineno, n.value) for n in _code_strings(tree) if n.value in PERSONAS]
    assert personas == [], f"{rel} names a demo persona in code: {personas}"
    names = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assert "_DEFAULT_USER" not in names


@pytest.mark.parametrize("rel", CREDENTIAL_SCRIPTS)
def test_the_credential_scripts_name_no_persona(rel):
    tree = ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))
    personas = [(n.lineno, n.value) for n in _code_strings(tree) if n.value in PERSONAS]
    assert personas == [], f"{rel} names a demo persona in code: {personas}"


def _password_name(name: str) -> bool:
    n = (name or "").lower()
    return n.endswith(("password", "passwd", "pwd"))


def _password_literals(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, name) of every non-empty string literal given to a password-named variable, attribute, keyword
    argument or parameter default. Never the value."""
    out = []

    def lit(v) -> bool:
        return isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value != ""

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and lit(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                name = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else "")
                if _password_name(name):
                    out.append((node.lineno, name))
        elif isinstance(node, ast.keyword) and node.arg and _password_name(node.arg) and lit(node.value):
            out.append((node.value.lineno, node.arg))
        elif isinstance(node, ast.arguments):
            pos = node.posonlyargs + node.args
            for a, d in zip(pos[len(pos) - len(node.defaults):], node.defaults):
                if _password_name(a.arg) and lit(d):
                    out.append((d.lineno, a.arg))
            for a, d in zip(node.kwonlyargs, node.kw_defaults):
                if d is not None and _password_name(a.arg) and lit(d):
                    out.append((d.lineno, a.arg))
    return out


def test_no_password_literal_in_resource_explorer_or_its_scripts():
    found = []
    for root in (PKG / "resource_explorer", SCRIPTS):
        for path in sorted(root.rglob("*.py")):
            for line, name in _password_literals(ast.parse(path.read_text(encoding="utf-8"))):
                found.append(f"{path.relative_to(PKG)}:{line} {name}")
    assert found == [], "a non-empty string literal is assigned to a password-named name:\n" + "\n".join(found)


def test_the_password_check_sees_each_form():
    src = ("A_PASSWORD = 'x'\nself_user_password: str = 'x'\nf(user_password='x')\n"
           "def g(password='x'): pass\ndef h(*, pwd='x'): pass\nobj.passwd = 'x'\n"
           "EMPTY_PASSWORD = ''\nPASSWORD_ENV = 'X'\n")
    names = [n for _line, n in _password_literals(ast.parse(src))]
    assert sorted(names) == sorted(["A_PASSWORD", "self_user_password", "user_password", "password", "pwd", "passwd"])


# ── behaviour: who a surveyor acts as ────────────────────────────────────────────────────────

def _surveyors():
    from resource_explorer.surveyors.arch_recovery.blueprint_materializer import BlueprintMaterializer
    from resource_explorer.surveyors.arch_recovery.materializer import ComponentMaterializer
    from resource_explorer.surveyors.arch_recovery.port_materializer import PortMaterializer
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor
    from resource_explorer.surveyors.egeria_publisher import EgeriaPublisher
    from resource_explorer.surveyors.egeria_reader import EgeriaReader
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor
    from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

    # (class, the method that resolves who acts: it returns the identity, or builds clients through the factory)
    return [
        (EgeriaPublisher, "resolve_identity"),
        (EgeriaReader, "connect"),
        (SurveyDefinitionReader, "principal"),
        (ComponentMaterializer, "resolve_identity"),
        (BlueprintMaterializer, "resolve_identity"),
        (PortMaterializer, "_connect"),
        (EgeriaDatabaseSurveyor, "principal"),
        (EgeriaFileSystemSurveyor, "connect"),
    ]


SURVEYOR_CASES = list(range(8))
ACCOUNT = "re-test-service-account"


@pytest.fixture
def factory(monkeypatch):
    """Replace the client factory with a recorder of the identity each build was asked for."""
    seen = []

    def fake_egeria_client(identity, **_kw):
        seen.append(identity)
        return SimpleNamespace(of=lambda cls, **_k: SimpleNamespace(cls=cls))

    monkeypatch.setattr(ec, "egeria_client", fake_egeria_client)
    return seen


@pytest.fixture
def service_account(monkeypatch):
    """A copy of the config with RE's service account set (a password made here, never a literal)."""
    from resource_explorer import config

    c = config.get_config().model_copy(deep=True)
    c.egeria.user_id = ACCOUNT
    c.egeria.user_password = secrets.token_hex(12)
    monkeypatch.setattr(config, "get_config", lambda: c)
    return c


def _who(cls, method, factory):
    obj = cls(platform_url="https://egeria.invalid:9443", view_server="view-server")
    out = getattr(obj, method)()
    return out if out is not None else (factory[-1] if factory else None)


@pytest.mark.parametrize("case", SURVEYOR_CASES)
def test_with_no_person_and_no_job_a_surveyor_refuses_and_builds_nothing(case, factory, monkeypatch):
    cls, method = _surveyors()[case]
    monkeypatch.setenv("EGERIA_USER", "erinoverview")       # a pyegeria fallback variable: never consulted
    obj = cls(platform_url="https://egeria.invalid:9443", view_server="view-server")
    assert obj.user_id == ""
    with pytest.raises(NoCallerIdentity):
        getattr(obj, method)()
    assert factory == []


@pytest.mark.parametrize("case", SURVEYOR_CASES)
def test_a_declared_job_acts_as_the_service_account_never_a_persona(case, factory, service_account, monkeypatch):
    cls, method = _surveyors()[case]
    monkeypatch.setenv("EGERIA_USER", "erinoverview")
    with acting_as(Daemon(DaemonReason.SCHEDULER)):
        who = _who(cls, method, factory)
    assert who is not None
    assert who.client_user == ACCOUNT
    assert who.user_id not in PERSONAS and who.client_user not in PERSONAS


def test_a_job_with_no_service_account_configured_refuses(monkeypatch):
    from resource_explorer import config

    c = config.get_config().model_copy(deep=True)
    c.egeria.user_id = ""
    monkeypatch.setattr(config, "get_config", lambda: c)
    with pytest.raises(NoServiceAccount):
        Daemon(DaemonReason.SCHEDULER)


# ── the scripts: explicit credentials only ───────────────────────────────────────────────────

@pytest.mark.parametrize("rel", CREDENTIAL_SCRIPTS)
def test_a_credential_script_requires_a_user(rel):
    """`--help` works; with no `--user-id` argparse stops (exit 2) before any password is asked for or any client
    built. Run in a child process with no input, so a prompt would fail rather than wait."""
    script = SCRIPTS / rel
    ok = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True,
                        stdin=subprocess.DEVNULL, timeout=60)
    assert ok.returncode == 0, ok.stderr
    assert "--user-id" in ok.stdout
    bare = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60)
    assert bare.returncode == 2
    assert "--user-id" in bare.stderr
