"""configdata/explorer.yaml is read at runtime (project owner's decision, 2026-12-08): one layer above the code
defaults, below the environment and .env. Its values match the defaults, so reading it changes nothing until someone
edits it; every key names a real setting, and every `${NAME:default}` names an environment variable that setting reads.
"""
from __future__ import annotations

import pytest

from resource_explorer import config as C

YAML_BACKED = [cls for cls in vars(C).values()
               if isinstance(cls, type) and issubclass(cls, C._YamlBacked) and cls is not C._YamlBacked]


@pytest.fixture
def yaml_says(monkeypatch):
    """Replace what the yaml says, for one test."""
    real = C.explorer_yaml

    def put(data: dict):
        real.cache_clear()
        monkeypatch.setattr(C, "explorer_yaml", lambda: data)
    yield put
    real.cache_clear()


@pytest.fixture
def clean_env(monkeypatch):
    """No environment variable or .env file that any yaml-backed setting reads."""
    for cls in YAML_BACKED:
        for name, f in cls.model_fields.items():
            for env in {name, name.upper(), (f.alias or name), (f.alias or name).upper()}:
                monkeypatch.delenv(env, raising=False)
        monkeypatch.setitem(cls.model_config, "env_file", None)


def test_every_section_of_the_yaml_has_a_class_and_every_class_its_section():
    paths = {cls.yaml_path for cls in YAML_BACKED}
    data = C.explorer_yaml()

    def sections(node, at=()):
        for k, v in node.items():
            if isinstance(v, dict):
                yield (*at, k)
                yield from sections(v, (*at, k))

    assert set(sections(data)) == paths
    for cls in YAML_BACKED:
        unknown = set(C.yaml_section(cls.yaml_path)) - set(cls.model_fields)
        assert not unknown, f"{'.'.join(cls.yaml_path)} names no such setting: {unknown}"


def test_the_yaml_matches_the_code_defaults_so_reading_it_changes_nothing(clean_env):
    for cls in YAML_BACKED:
        built = cls()
        for name, value in C.yaml_section(cls.yaml_path).items():
            default = cls.model_fields[name].default
            assert getattr(built, name) == default, f"{'.'.join(cls.yaml_path)}.{name}: yaml {value!r}, code {default!r}"


def test_every_env_name_in_the_yaml_is_one_its_setting_reads():
    import re

    for cls in YAML_BACKED:
        node = C.explorer_yaml()
        for key in cls.yaml_path:
            node = node[key]
        for name, raw in node.items():
            m = re.match(r"^\$\{(\w+):", raw) if isinstance(raw, str) else None
            if m:
                assert cls.model_fields[name].alias == m.group(1), \
                    f"{'.'.join(cls.yaml_path)}.{name} names {m.group(1)}, which that setting does not read"


def test_an_edited_yaml_value_is_used(yaml_says, clean_env):
    yaml_says({"rag": {"min_score": 0.3}, "embeddings": {"dimension": 512},
               "observability": {"mlflow": {"experiment_name": "resource-explorer"}}})
    assert C.RAGConfig().min_score == 0.3
    assert C.EmbeddingsConfig().dimension == 512
    assert C.MLflowConfig().experiment_name == "resource-explorer"
    assert C.RAGConfig().top_k == 10                                  # not in the yaml: the code default


def test_the_environment_wins_over_the_yaml(yaml_says, clean_env, monkeypatch):
    yaml_says({"rag": {"min_score": 0.3}, "github": {"requests_per_hour": 100}})
    monkeypatch.setenv("MIN_SCORE", "0.45")           # RAGConfig reads its bare field name
    assert C.RAGConfig().min_score == 0.45
    assert C.GitHubConfig().requests_per_hour == 100


def test_a_missing_or_unreadable_yaml_falls_back_to_the_code_defaults(monkeypatch, tmp_path, caplog, clean_env):
    C.explorer_yaml.cache_clear()
    monkeypatch.setattr(C, "EXPLORER_YAML", tmp_path / "absent.yaml")
    with caplog.at_level("WARNING", logger=C.__name__):
        assert C.explorer_yaml() == {} and C.RAGConfig().min_score == C.RAGConfig.model_fields["min_score"].default
    assert any("is missing" in r.getMessage() for r in caplog.records), "a missing yaml is logged, as the PR says"
    caplog.clear()
    C.explorer_yaml.cache_clear()
    bad = tmp_path / "bad.yaml"
    bad.write_text("rag: [unclosed\n")
    monkeypatch.setattr(C, "EXPLORER_YAML", bad)
    with caplog.at_level("WARNING", logger=C.__name__):
        assert C.explorer_yaml() == {}
    assert any("could not be read" in r.getMessage() for r in caplog.records)
    C.explorer_yaml.cache_clear()


def test_the_start_limits_are_config_py_defaults_not_yaml():
    """Project owner's decision, 2026-12-08: "Move start: to config.py". The yaml has no start section, and a start
    section put back in it is not read."""
    assert "start" not in C.explorer_yaml()
    assert C.StartSettings not in YAML_BACKED and not hasattr(C.StartSettings, "yaml_path")
    assert C.StartSettings.model_fields["dormancy_days"].default == 90
    assert C.StartSettings.model_fields["stale_survey_repo_days"].default == 30


def test_a_setting_says_which_layer_gave_its_value(yaml_says, clean_env, monkeypatch, tmp_path):
    """Review of #1207: a settings view shows "yaml" beside a value that came from the file, next to the environment,
    .env and the default."""
    yaml_says({"rag": {"min_score": 0.3}})
    rag = C.RAGConfig()
    assert C.setting_source(rag, "min_score") == C.SOURCE_YAML
    assert C.setting_source(rag, "top_k") == C.SOURCE_DEFAULT
    monkeypatch.setenv("MIN_SCORE", "0.4")
    assert C.setting_source(C.RAGConfig(), "min_score") == C.SOURCE_ENV
    monkeypatch.delenv("MIN_SCORE")
    env = tmp_path / "x.env"
    env.write_text("TOP_K=7\n")
    monkeypatch.setitem(C.RAGConfig.model_config, "env_file", str(env))
    got = C.RAGConfig()
    assert got.top_k == 7 and C.setting_source(got, "top_k") == C.SOURCE_DOTENV
    assert C.setting_source(got, "min_score") == C.SOURCE_YAML


def test_the_quality_settings_view_uses_the_shared_source_words(monkeypatch):
    from resource_explorer.web.routes import quality_checks

    rows = quality_checks.describe_settings()["settings"]
    assert rows and all(r["source"] in (C.SOURCE_ENV, C.SOURCE_DOTENV, C.SOURCE_YAML, C.SOURCE_DEFAULT) for r in rows)
