"""Translate a layout profile's conformance part into Egeria's directory-layout template (layout parity, step 2).

A profile has a recognition part (rules, roles, relevance, states: RE only) and a conformance part (`path_grammar`,
`allowed_only`, `required`), which is what Egeria can check. `translate` writes the conformance part in the template form
Egeria's `DirectoryLayout.fromTemplate` reads and `egeria_layout.parse_template` reads the same way: one path per line from
the scanned root, a directory with a trailing `/`, a variable name as `{token:regex}`, and `[optional]` / `[multiple]` flags.

The mapping:

* the closed sets (`allowed_only`) give each directory its children; a directory with no closed set has no children, so
  neither engine checks below it;
* a segment is required only when the profile's `required` list names it (unconditionally); everything else is
  `[optional]`, variable directories included: RE never reports a missing variable directory, so neither may the
  template (the parity rule adopted 2026-12-07);
* a variable directory is `[multiple]`, and so is a file glob of `allowed_only.files` (`*.step`), written as one variable
  file segment `{file:<regex>}` with the glob's regex, as pyegeria's translator writes it;
* siblings are written in a fixed order: the required ones in `required` order, then the other fixed names in
  `allowed_only` order (directories, then files), then the variable directories; each directory is followed by its own
  children.

What Egeria cannot say is listed, never guessed (`Translation.not_carried`), each with the gap it waits on:

* gap 1: a conditional requirement (`when_absent`, `when_present`): written `[optional]`;
* gap 2: a misnamed catch-all (a path pattern whose token can never match, `(?!)`): left out, so Egeria reports such a
  folder as an unexpected directory;
* gap 5: name grammars, content checks, manifest reading and structural rules;
* gap 6: a token shared across levels (`{cid}` at every level): each level's token stands alone in Egeria;
* gap 9: a token regex outside the subset Java and Python read the same way: that pattern and its subtree are left out.

A profile with no conformance part translates to an empty template, which is not published: an empty Egeria layout
scores 100%, which would read as "conforms".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .egeria_layout import parse_template, shared_regex_problem
from .grammar import is_glob
from .layout_profile import SHIPPED_DIR, glob_to_regex, load_profile

#: A token regex that never matches: a path pattern written with it is a misnamed catch-all (gap 2).
NEVER_MATCHES = "(?!)"
_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

GAP_WORDS = {
    1: "a conditional requirement (Egeria to add one)",
    2: "a misnamed form (Egeria reports an unexpected directory)",
    5: "a check Egeria's layouts do not have (undecided, per family)",
    6: "a token shared across levels (not compared by either engine yet)",
    9: "a token regex outside the subset Java and Python read the same way",
}


class TranslationError(ValueError):
    """The profile cannot be translated as it stands (not a partial translation: nothing is produced)."""


@dataclass
class Translation:
    profile_id: str
    version: str
    template: str                                    # "" when there is nothing to publish
    not_carried: list = field(default_factory=list)  # {"gap", "item", "what"}, in the order found

    @property
    def publishable(self) -> bool:
        return bool(self.template)

    @property
    def gaps(self) -> list:
        return sorted({n["gap"] for n in self.not_carried})

    def description(self) -> str:
        head = f"Translated from layout profile {self.profile_id} {self.version}."
        if not self.not_carried:
            return head
        return head + " Not carried: " + "; ".join(f"{n['item']} (gap {n['gap']}: {n['what']})" for n in self.not_carried) + "."

    def additional_properties(self) -> dict:
        """String values only, as Egeria's additionalProperties holds them."""
        return {"sourceProfile": self.profile_id, "sourceVersion": self.version,
                "notCarried": "; ".join(f"gap {n['gap']}: {n['item']}" for n in self.not_carried)}


@dataclass
class _Pattern:
    id: str
    segments: list          # the pattern's path segments, raw
    tokens: dict            # token -> regex

    @property
    def name(self) -> str:
        return self.segments[-1]

    @property
    def variable(self) -> bool:
        return bool(_TOKEN.search(self.name))

    def rendered(self) -> str:
        return _TOKEN.sub(lambda m: f"{{{m.group(1)}:{self.tokens[m.group(1)]}}}", self.name)


def _profile_doc(profile: str, profiles_dir) -> tuple:
    p = Path(profile)
    if p.suffix not in (".yaml", ".yml"):
        p = Path(profiles_dir or SHIPPED_DIR) / f"{profile}.yaml"
    if not p.is_file():
        raise TranslationError(f"profile file not found: {p}")
    return yaml.safe_load(p.read_text(encoding="utf-8")), p


def translate(profile: str, profiles_dir: Path | str | None = None) -> Translation:
    """Translate a profile (an id in `profiles_dir`, the shipped profiles by default, or a path to its .yaml)."""
    doc, path = _profile_doc(profile, profiles_dir)
    composed = load_profile(str(path))                       # validates it, and resolves what it extends
    own = {k: [x["id"] for x in doc.get(k) or []] for k in ("path_grammar", "allowed_only", "required")}
    inherited = sorted({c.id for k in own for c in getattr(composed, k)} - {i for ids in own.values() for i in ids})
    if inherited:
        raise TranslationError(f"{composed.profile_id}: conformance items inherited from an extended profile "
                               f"({', '.join(inherited)}) are not translated yet")
    out = Translation(composed.profile_id, composed.version, "")
    if not any(own.values()):
        return out

    def skip(gap: int, item: str) -> None:
        out.not_carried.append({"gap": gap, "item": item, "what": GAP_WORDS[gap]})

    patterns: dict = {}
    for raw in doc.get("path_grammar") or []:
        tokens = {t: _token_regex(v) for t, v in (raw.get("tokens") or {}).items()}
        pat = _Pattern(raw["id"], raw["pattern"].split("/"), tokens)
        if any(rx == NEVER_MATCHES for rx in tokens.values()):
            skip(2, pat.id)
            continue
        bad = [t for t, rx in tokens.items() if shared_regex_problem(rx)]
        if bad:
            skip(9, f"{pat.id} ({', '.join(bad)})")
            continue
        patterns[pat.id] = pat

    allowed: dict = {}                                       # parent ("." or a pattern id) -> (dir ids, file names)
    for raw in doc.get("allowed_only") or []:
        if raw.get("name_grammar"):
            skip(5, f"{raw['id']} name grammar")
        if raw.get("not_checked"):
            skip(5, f"{raw['id']} not_checked")
        under = raw["under"] if isinstance(raw["under"], list) else [raw["under"]]
        for u in under:
            dirs, files = allowed.setdefault(u, ([], []))
            dirs.extend(d for d in raw.get("dirs") or [] if d not in dirs)
            files.extend(f for f in raw.get("files") or [] if f not in files)

    required: dict = {}                                      # parent -> [(name, condition or None)]
    for raw in doc.get("required") or []:
        of, name = raw.get("of") or ".", raw.get("path") or raw.get("file")
        if not name or raw.get("for_each"):
            raise TranslationError(f"{composed.profile_id}: required {raw['id']} has a form the translator does not read yet")
        cond = raw.get("when_absent") or raw.get("when_present")
        if cond:
            skip(1, raw["id"])
        required.setdefault(of, []).append((name, cond))
    for key in ("name_grammar", "content_checks", "manifest_reading", "structural_rules"):
        if doc.get(key):
            skip(5, key)

    lines: list = []

    def emit(parent: str, prefix: str) -> None:
        dirs, files = allowed.get(parent, ([], []))
        kids = [patterns[d] for d in dirs if d in patterns]
        reqs = required.get(parent, [])
        by_name = {k.name: k for k in kids if not k.variable}
        done: set = set()
        ordered: list = []
        for name, cond in reqs:                           # 1. the required ones, in `required` order
            if name in done:
                continue
            done.add(name)
            ordered.append((by_name.get(name), name, not cond))
        for k in kids:                                       # 2. the other fixed names: directories, then files
            if not k.variable and k.name not in done:
                done.add(k.name)
                ordered.append((k, k.name, False))
        for f in files:
            if f not in done:
                done.add(f)
                ordered.append((None, f, False))
        for k in kids:                                       # 3. the variable directories
            if k.variable:
                ordered.append((k, k.name, False))
        for pat, name, is_required in ordered:
            if pat is None and is_glob(name):                # Egeria reads `*.step` as a name; the regex says what it means
                rx = glob_to_regex(name)[1:-1]
                if shared_regex_problem(rx):
                    skip(9, f"file glob {name}")
                    continue
                lines.append(prefix + "{file:" + rx + "} [optional] [multiple]")
                continue
            if pat is None:
                lines.append(prefix + name + ("" if is_required else " [optional]"))
                continue
            flags = ("" if is_required else " [optional]") + (" [multiple]" if pat.variable else "")
            path = prefix + pat.rendered() + "/"
            lines.append(path + flags)
            emit(pat.id, path)

    emit(".", "")
    for t in sorted({t for pat in patterns.values() for t in pat.tokens if _shared_across_levels(t, patterns)}):
        skip(6, "{" + t + "}")
    out.template = "\n".join(lines) + "\n" if lines else ""
    if out.template:
        parse_template(out.template)                         # what is written must read back
    return out


def _token_regex(definition: dict) -> str:
    """A token's regex: its own, or its `values` as an alternation (longest first, as the recognizer builds it)."""
    if "regex" in definition:
        return str(definition["regex"])
    values = sorted((str(v) for v in definition["values"]), key=lambda v: (-len(v), v))
    return "|".join(re.escape(v) for v in values)


def _shared_across_levels(token: str, patterns: dict) -> bool:
    """A token that a path pattern uses at more than one level (`campaign={cid}/dp=...` written as `{cid}` at every level
    below): the profile means the same value at each level; Egeria's template cannot say so."""
    for pat in patterns.values():
        levels = [i for i, seg in enumerate(pat.segments) if token in _TOKEN.findall(seg)]
        if levels and len(pat.segments) > 1 and levels[0] < len(pat.segments) - 1:
            return True
    return False


def main(argv=None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Write a layout profile's conformance part as an Egeria directory-layout template.")
    ap.add_argument("profile", help="a profile id (the shipped profiles) or a path to a profile .yaml")
    ap.add_argument("--profiles-dir", default=None)
    args = ap.parse_args(argv)
    try:
        t = translate(args.profile, args.profiles_dir)
    except TranslationError as exc:
        print(f"not translated: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(t.template)
    print(t.description(), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
