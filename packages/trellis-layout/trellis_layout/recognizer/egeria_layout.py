"""The parity path: Egeria's directory-layout check, in Python, so RE and Egeria give the same findings and score for a published layout.

Egeria (file-survey-connectors, `surveyfolder/layout/`: DirectoryLayout.fromTemplate and validate, PathSegment, LayoutValidation) reads a
layout as a TEMPLATE, one path per line, and judges a folder tree against it. This module reads the same template and judges a list of
entries (names only; no file is opened) by the same rules:

  * every entry of a directory that has a segment list is one check; entries whose names start with a dot are neither checked nor counted;
  * an entry matches a segment of its own type (file or directory); a fixed-name segment wins over a variable one, and among variable
    segments the first in template order wins;
  * no match: UNEXPECTED_FILE / UNEXPECTED_DIRECTORY, relativePath the entry, expectedPattern every sibling segment pattern of that type
    joined with " | " (a directory pattern with a trailing "/"; "no files" / "no directories" when there are none);
  * a second match of a segment that is not [multiple]: TOO_MANY, expectedPattern the segment's pattern;
  * a matched directory whose segment has children is looked into, unless it is a symbolic link (checked by name, never descended);
    nothing below an unexpected directory is looked at;
  * after the entries, each required segment with no match is one more check and MISSING_REQUIRED, relativePath the directory
    ("" at the root), expectedPattern the segment's pattern (with "/" for a directory);
  * score: 100 when there are no violations or no checks, else (checks - violations) * 100 // checks, never below 0.

Recognition relevance (a profile's `hidden` roles) never reaches this path: every listed entry is judged.

Regexes. A template token `{name:regex}` is Java in Egeria and Python here. A template is refused unless each regex is in a subset both
read the same way (`shared_regex_problem`): literals, `.`, character classes and ranges, `\\d`, quantifiers (greedy or lazy), groups
without names or flags, alternation and lookahead. Anything else is refused rather than guessed at.

Entries (`read_entries`): one per line, relative, `/`-separated; a trailing `/` marks a directory (an empty one, when nothing is listed
below it); a second tab-separated field `symlink` marks a symbolic link. Any other second field (an RE path list's size) is ignored,
so an RE path list of files can be read as it is. Parent directories are implied by the paths below them.
"""
from __future__ import annotations

import re
from re import _constants as sc, _parser as sre_parse   # the stdlib's own parser (sre_parse is deprecated since 3.11)
from dataclasses import dataclass, field
from pathlib import Path

DIRECTORY = "directory"
FILE = "file"
ANY_TEXT = "[^/]+?"
_FLAG = re.compile(r"\s+\[(optional|multiple|role=[^\]]*)]\s*$")
_QUANT = re.compile(r"\{\d+(,\d*)?\}")
VIOLATION_TYPES = ("MISSING_REQUIRED", "UNEXPECTED_FILE", "UNEXPECTED_DIRECTORY", "TOO_MANY")


class LayoutTemplateError(ValueError):
    pass


# ---- the shared regex subset (row 9) ------------------------------------------------------------------------------------------------------------
_OK_OPS = {sc.LITERAL, sc.NOT_LITERAL, sc.ANY, sc.IN, sc.MAX_REPEAT, sc.MIN_REPEAT, sc.SUBPATTERN, sc.BRANCH, sc.ASSERT, sc.ASSERT_NOT,
           sc.FAILURE}                                       # FAILURE: an empty negative lookahead, (?!)
_OK_IN = {sc.LITERAL, sc.RANGE, sc.NEGATE, sc.CATEGORY}
_OK_CATEGORIES = {sc.CATEGORY_DIGIT, sc.CATEGORY_NOT_DIGIT}


def _raw_problem(rx: str) -> str | None:
    """What the parsed form cannot show: an unescaped brace that is not a quantifier, a nested class / class intersection, which
    Java reads as set operations and Python as literal characters, and the escapes and comment group the two read differently
    or one refuses (Java 21 against Python, probed side by side): `(?#...)`, `\\v`, `[\\b]`, `\\0` and other numeric escapes,
    and `\\U`."""
    i, in_class = 0, False
    while i < len(rx):
        ch = rx[i]
        if ch == "\\":
            nxt = rx[i + 1:i + 2]
            if nxt == "v":
                return "\\v (Java also matches a newline with it)"
            if nxt == "U":
                return "\\U (Java has no such escape)"
            if nxt.isdigit():
                return "a numeric escape (\\0, an octal escape or a back-reference)"
            if nxt == "b" and in_class:
                return "[\\b] (Java refuses it)"
            i += 2
            continue
        if ch == "(" and not in_class and rx.startswith("(?#", i):
            return "a comment group (?#...) (Java refuses it)"
        if in_class:
            if ch == "]":
                in_class = False
            elif ch == "[" or rx.startswith("&&", i):
                return "a nested character class or && inside a class"
        elif ch == "[":
            in_class = True
            if rx.startswith("^", i + 1):
                i += 1
            if rx.startswith("]", i + 1):
                i += 1                                    # a leading ] is a literal in both
        elif ch == "{":
            m = _QUANT.match(rx, i)
            if m is None or i == 0:
                return "a { that is not a quantifier"
            i = m.end()
            continue
        elif ch == "}":
            return "a } that is not part of a quantifier"
        i += 1
    return None


_OP_WORDS = {"AT": "an anchor or word boundary (a token is always matched whole)", "GROUPREF": "a back-reference",
             "GROUPREF_EXISTS": "a conditional group", "POSSESSIVE_REPEAT": "a possessive quantifier", "ATOMIC_GROUP": "an atomic group"}


def _walk(items) -> str | None:
    for op, av in items:
        if op not in _OK_OPS:
            return _OP_WORDS.get(str(op), str(op).lower())
        if op == sc.IN:
            for iop, iav in av:
                if iop not in _OK_IN or (iop == sc.CATEGORY and iav not in _OK_CATEGORIES):
                    return "a class escape other than \\d (\\w, \\s and \\b differ between Java and Python)"
        elif op in (sc.MAX_REPEAT, sc.MIN_REPEAT):
            p = _walk(av[2])
            if p:
                return p
        elif op == sc.SUBPATTERN:
            _group, add_flags, del_flags, sub = av
            if add_flags or del_flags:
                return "inline flags"
            p = _walk(sub)
            if p:
                return p
        elif op == sc.BRANCH:
            for alt in av[1]:
                p = _walk(alt)
                if p:
                    return p
        elif op in (sc.ASSERT, sc.ASSERT_NOT):
            direction, sub = av
            if direction != 1:
                return "a lookbehind"
            p = _walk(sub)
            if p:
                return p
    return None


def shared_regex_problem(rx: str) -> str | None:
    """None when `rx` is in the subset Java and Python read the same way; otherwise what is outside it.

    \\d and \\D stay in the subset: a token is compiled with re.ASCII (`Segment`), so they match ASCII digits only, as Java's do.
    `.` stays too, with one known difference: Java's `.` matches none of \\n, \\r, U+0085, U+2028 and U+2029, while Python's
    misses only \\n. A file or folder name holding one of the other four is the one case where the two can differ."""
    if re.match(r".*\(\?<[A-Za-z]", rx):
        return "a named group"                            # Java's (?<name>...); Python does not parse it
    p = _raw_problem(rx)
    if p:
        return p
    try:
        parsed = sre_parse.parse(rx)
    except re.error as exc:
        return f"not a valid regex ({exc})"
    if parsed.state.groupdict:
        return "a named group"
    if parsed.state.flags & ~(sc.SRE_FLAG_UNICODE):
        return "inline flags"
    return _walk(parsed)


# ---- the template -----------------------------------------------------------------------------------------------------------------------------
@dataclass(eq=False)
class Segment:
    type: str
    pattern: str
    required: bool = True
    multiple: bool = False
    role: str | None = None
    children: list = field(default_factory=list)

    def __post_init__(self):
        self.variable = "{" in self.pattern
        self.rx = re.compile(_compile(self.pattern), re.ASCII)      # \d and \D as Java reads them: ASCII digits only

    def matches(self, name: str) -> bool:
        return self.rx.fullmatch(name) is not None

    @property
    def shown(self) -> str:
        return self.pattern + ("/" if self.type == DIRECTORY else "")


def _compile(pattern: str) -> str:
    out, literal, i = [], [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch != "{":
            literal.append(ch)
            i += 1
            continue
        depth, end = 1, i + 1
        while end < len(pattern) and depth > 0:
            depth += {"{": 1, "}": -1}.get(pattern[end], 0)
            end += 1
        if depth > 0:
            raise LayoutTemplateError(f"the name pattern {pattern} has a variable that is not closed with }}")
        if literal:
            out.append(re.escape("".join(literal)))
            literal = []
        var = pattern[i + 1:end - 1]
        colon = var.find(":")
        if 0 <= colon < len(var) - 1:
            rx = var[colon + 1:]
            why = shared_regex_problem(rx)
            if why:
                raise LayoutTemplateError(f"the name pattern {pattern}: regex {rx!r} is outside the shared Java/Python subset: {why}")
            out.append(f"(?:{rx})")
        else:
            out.append(ANY_TEXT)
        i = end
    if literal:
        out.append(re.escape("".join(literal)))
    return "".join(out)


def _split(path: str) -> list:
    names, cur, depth = [], [], 0
    for ch in path:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "/" and depth <= 0:
            if cur:
                names.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        names.append("".join(cur))
    return names


def parse_template(text: str) -> list:
    """The template's top-level segments, built as DirectoryLayout.fromTemplate builds them."""
    top: list = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        optional = multiple = False
        role = None
        m = _FLAG.search(line)
        while m:
            flag = m.group(1)
            if flag == "optional":
                optional = True
            elif flag == "multiple":
                multiple = True
            else:
                role = flag[len("role="):].strip()
            line = line[:m.start()]
            m = _FLAG.search(line)
        last_is_dir = line.endswith("/")
        names = _split(line)
        if not names:
            raise LayoutTemplateError(f"the layout template line {raw!r} has no path")
        siblings = top
        for i, name in enumerate(names):
            last = i == len(names) - 1
            kind = FILE if last and not last_is_dir else DIRECTORY
            seg = next((s for s in siblings if s.type == kind and s.pattern == name), None)
            if seg is None:
                seg = Segment(kind, name)
                siblings.append(seg)
            if last:
                seg.required = not optional
                seg.multiple = multiple
                if role:
                    seg.role = role
            siblings = seg.children
    return top


# ---- the entries ------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Tree:
    dirs: dict = field(default_factory=lambda: {"": {}})    # directory -> {entry name: (is_dir, is_link)}

    def add(self, path: str, is_dir: bool, is_link: bool = False) -> None:
        parts = path.split("/")
        for i in range(len(parts) - 1):
            parent, name = "/".join(parts[:i]), parts[i]
            self.dirs.setdefault(parent, {}).setdefault(name, (True, False))
            self.dirs.setdefault("/".join(parts[:i + 1]), {})
        parent = "/".join(parts[:-1])
        self.dirs.setdefault(parent, {})[parts[-1]] = (is_dir, is_link)
        if is_dir and not is_link:
            self.dirs.setdefault(path, {})


def read_entries(lines) -> Tree:
    t = Tree()
    for n, line in enumerate(lines, 1):
        line = line.rstrip("\n").rstrip("\r")
        if not line.strip():
            continue
        path, _, rest = line.partition("\t")
        is_link = rest.strip() == "symlink"
        is_dir = path.endswith("/")
        path = path.rstrip("/")
        if path.startswith("./"):
            path = path[2:]
        if not path or path.startswith("/") or any(s in ("", ".", "..") for s in path.split("/")):
            raise ValueError(f"line {n}: {line!r} is not a relative path")
        t.add(path, is_dir, is_link)
    return t


def read_entries_file(path: Path) -> Tree:
    with open(path, encoding="utf-8") as fh:
        return read_entries(fh)


# ---- the check --------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Validation:
    violations: list = field(default_factory=list)          # {violationType, relativePath, expectedPattern}
    checked: int = 0

    @property
    def score(self) -> int:
        if not self.violations or self.checked == 0:
            return 100
        ok = self.checked - len(self.violations)
        return 0 if ok <= 0 else ok * 100 // self.checked

    def expected(self) -> dict:
        """The suite's expected.json form: violations sorted, with checkedCount and conformanceScore."""
        return {"violations": sorted(self.violations, key=lambda v: (v["relativePath"], v["violationType"], v["expectedPattern"])),
                "checkedCount": self.checked, "conformanceScore": self.score}


def _find(segments, kind, name):
    var = None
    for s in segments:
        if s.type == kind and s.matches(name):
            if not s.variable:
                return s
            if var is None:
                var = s
    return var


def _expected_patterns(segments, kind):
    shown = [s.shown for s in segments if s.type == kind]
    return " | ".join(shown) if shown else ("no files" if kind == FILE else "no directories")


def validate(segments: list, tree: Tree) -> Validation:
    v = Validation()
    if segments:
        _validate_dir(tree, "", segments, v)
    return v


def _validate_dir(tree: Tree, d: str, segments: list, v: Validation) -> None:
    counts: dict = {}
    for name in sorted(tree.dirs.get(d, {})):                 # Java sorts File objects by path; under one directory that is by name
        if name.startswith("."):
            continue
        is_dir, is_link = tree.dirs[d][name]
        path = f"{d}/{name}" if d else name
        kind = DIRECTORY if is_dir else FILE
        v.checked += 1
        seg = _find(segments, kind, name)
        if seg is None:
            v.violations.append({"violationType": "UNEXPECTED_DIRECTORY" if is_dir else "UNEXPECTED_FILE", "relativePath": path,
                                 "expectedPattern": _expected_patterns(segments, kind)})
            continue
        counts[id(seg)] = counts.get(id(seg), 0) + 1
        if counts[id(seg)] > 1 and not seg.multiple:
            v.violations.append({"violationType": "TOO_MANY", "relativePath": path, "expectedPattern": seg.pattern})
        elif is_dir and seg.children and not is_link:
            _validate_dir(tree, path, seg.children, v)
    for seg in segments:
        if seg.required and id(seg) not in counts:
            v.checked += 1
            v.violations.append({"violationType": "MISSING_REQUIRED", "relativePath": d, "expectedPattern": seg.shown})


def check(template_text: str, tree: Tree) -> Validation:
    return validate(parse_template(template_text), tree)


# ---- the hint (row 2): recognition, not conformance --------------------------------------------------------------------------------------------
def misnamed_hints(violations: list, path_grammar=(), name_grammar=(), allowed_files=()) -> dict:
    """relativePath -> hint, for an unexpected entry that has the SHAPE of something the profile allows (grammar.PathPattern.shaped for a
    directory; an allowed file name ignoring case, or a name grammar's shape, for a file). The hint never changes the finding, its type
    or the score: "looks like a misnamed <yields or id>"."""
    out = {}
    lower = {f.lower(): f for f in allowed_files}
    for x in violations:
        p = x["relativePath"]
        name = p.rpartition("/")[2]
        if x["violationType"] == "UNEXPECTED_DIRECTORY":
            pp = next((g for g in path_grammar if g.shaped(p)), None)
            if pp is not None:
                out[p] = {"hint": "misnamed", "looks_like": pp.yields or pp.id, "rule_id": pp.id}
        elif x["violationType"] == "UNEXPECTED_FILE":
            if name.lower() in lower:
                out[p] = {"hint": "misnamed", "looks_like": lower[name.lower()], "reason": "case"}
            else:
                g = next((g for g in name_grammar if g.shaped(name)), None)
                if g is not None:
                    out[p] = {"hint": "misnamed", "looks_like": g.id, "rule_id": g.id}
    return out
