"""Every `resource-explorer` command shown in the install and user guides exists, with the options shown.

The README and the configuration guide once told new users to run `add-project`, `add-database` and `index`, none of which
existed. Only code blocks are read: prose that names the program is not a command."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.main import get_command

from resource_explorer.cli.main import app

REPO = Path(__file__).resolve().parents[3]
RE_DOCS = REPO / "packages" / "resource-explorer"
GUIDES = [REPO / "README.md", REPO / "QUICKSTART.md", REPO / "docs" / "deploying-trellis-with-quickstart.md",
          RE_DOCS / "README.md", *sorted((RE_DOCS / "docs").glob("*.md")), *sorted((RE_DOCS / "docs" / "tutorial").glob("*.md"))]
_CALL = re.compile(r"^\s*(?:\$ )?(?:uv run (?:--package \S+ )?)?resource-explorer((?: +[^#|&;>]+)?)")


def commands_in(text: str) -> list[str]:
    """The arguments of each `resource-explorer` call in the text's code blocks, with continued lines joined."""
    out: list[str] = []
    for block in re.findall(r"^\s*```[^\n]*\n(.*?)^\s*```", text, re.S | re.M):
        for line in block.replace("\\\n", " ").split("\n"):
            if m := _CALL.match(line):
                out.append(m.group(1).strip())
    return out


def problem(arguments: str) -> str | None:
    command, path, given = get_command(app), [], []
    for word in arguments.split():
        if hasattr(command, "commands"):
            if word.startswith("-"):
                return None  # an option of the group itself, such as --help
            if word not in command.commands:
                return f"no command {' '.join([*path, word])!r}"
            command = command.commands[word]
            path.append(word)
        elif command.context_settings.get("ignore_unknown_options"):
            return None  # it hands its options to a script, which checks them
        elif word.startswith("--") and word != "--help":
            option = word.split("=")[0]
            given.append(option)
            if not any(option in [*p.opts, *p.secondary_opts] for p in command.params):
                return f"{' '.join(path)!r} has no option {option}"
        elif re.fullmatch("-[a-zA-Z]", word):
            given.append(word)
    if hasattr(command, "commands") or "--help" in arguments.split() or not given:
        return None  # a command named without its options is a mention of it
    missing = [p.opts[0] for p in command.params if p.param_type_name == "option" and p.required and p.prompt is None
               and not set(given) & {*p.opts, *p.secondary_opts}]
    return f"{' '.join(path)!r} lacks {', '.join(missing)}" if missing else None


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: str(p.relative_to(REPO)))
def test_every_command_a_guide_shows_exists(guide):
    wrong = [f"resource-explorer {a}: {p}" for a in commands_in(guide.read_text(encoding="utf-8")) if (p := problem(a))]
    assert not wrong, "\n".join(wrong)


def test_the_check_catches_an_option_that_was_left_out():
    whole = "database register a --type postgresql --host h --port 1 --database d"
    assert problem(whole) is None and problem("database register") is None
    assert problem(whole.replace("--type postgresql ", "")) == "'database register' lacks --type"


def test_the_check_reads_commands_and_catches_a_wrong_one():
    text = "```bash\nuv run resource-explorer add-project x\nresource-explorer database register a \\\n  --hosts b\n```\n`resource-explorer nope`\n"
    assert commands_in(text) == ["add-project x", "database register a    --hosts b"]
    assert [problem(a) for a in commands_in(text)] == ["no command 'add-project'", "'database register' has no option --hosts"]
    assert sum(len(commands_in(g.read_text(encoding="utf-8"))) for g in GUIDES) > 10
