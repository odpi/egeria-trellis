"""Turning source material into trees.

This module defines **the contract** a parse must satisfy, the **registry** that
resolves a source kind to an adapter, and the two adapters that need nothing
beyond the standard library.

Adapters needing tree-sitter or a PDF library belong here too, in sibling
modules behind optional extras (`[code]`, `[pdf]`) -- not in the apps. An
earlier version of this docstring said they lived in "the apps that already
depend on them"; both apps already depend on both libraries, so that rule named
both and routed nothing, and following it would have duplicated the same parser
twice. The real requirement is that a consumer wanting only the model and store
pays for no parser, which extras give without the duplication.

Adapters from an extra must import their library INSIDE parse(), not at module
import time, so that importing this package with the extra uninstalled fails at
resolve() with a clear message rather than at import with a stack trace.

**Absence of an adapter degrades, it never blocks.** An unrecognised kind falls
back to GenericTextAdapter: one rung, flat blocks, no structure. The artifact is
ingested and usable immediately, and a later adapter improves fidelity without a
migration. Adapters are an optimisation over a working default, not a gate in
front of one. Which path ran is recorded in Provenance.extraction_fidelity, so a
low-confidence extraction stays visible rather than being indistinguishable from
a clean structural parse.

**Two rungs are free; one is not.** An adapter can emit FULL (the span's own
text) and IDENTIFIERS (titles, names -- structure it already computed) without
any model at all. SUMMARY needs a summariser, runs at ingest rather than on the
hot path, and is deliberately not an adapter's job.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Protocol, runtime_checkable

from trellis_artifact_tree.model import ArtifactTree, Node, Provenance, Rung


@runtime_checkable
class Adapter(Protocol):
    name: str
    fidelity: str

    def handles(self, kind: str) -> bool: ...

    def parse(self, artifact_id: str, source, provenance: Provenance) -> ArtifactTree: ...
    """`source` is str for text adapters, and bytes or a path for binary ones
    (a PDF is not a str). Each adapter states what it accepts and raises
    TypeError on anything else -- a binary adapter handed a str should fail
    loudly, not decode it into nonsense."""


def _require_text(source, adapter_name: str) -> str:
    """Text adapters need str. Decoding bytes here would let a binary file
    parse into plausible garbage instead of failing where it can be seen."""
    if not isinstance(source, str):
        raise TypeError(
            f"{adapter_name} adapter needs str, got {type(source).__name__}"
        )
    return source


def _finish(
    artifact_id: str, provenance: Provenance, fidelity: str, nodes: list[Node]
) -> ArtifactTree:
    """Stamp fidelity from the adapter that actually ran, not from the caller.

    The caller supplies provenance describing the SOURCE; only the adapter knows
    whether structure was recovered or fallen back on.
    """
    return ArtifactTree(
        artifact_id=artifact_id,
        provenance=replace(provenance, extraction_fidelity=fidelity),
        nodes=tuple(nodes),
    )


class GenericTextAdapter:
    """The floor. Never fails on content, and every other adapter is measured
    against it.

    Blank-line-separated blocks under a single root. No nesting is claimed,
    because none was recovered -- a flat tree is an honest representation of
    "we could not read the structure", where a fabricated hierarchy would not be.
    """

    name = "generic-text"
    fidelity = "generic-text"

    def handles(self, kind: str) -> bool:
        return True  # the fallback handles everything

    def parse(self, artifact_id: str, source, provenance: Provenance) -> ArtifactTree:
        text = _require_text(source, self.name)
        root = Node(f"{artifact_id}:root", artifact_id, "document",
                    title=provenance.source_id)
        nodes = [root]
        cursor, ordinal = 0, 0
        for block in re.split(r"\n\s*\n", text):
            start = text.find(block, cursor)
            if not block.strip():
                cursor = start + len(block) if start >= 0 else cursor
                continue
            cursor = start + len(block)
            nodes.append(Node(
                node_id=f"{artifact_id}:b{ordinal}", artifact_id=artifact_id,
                kind="block", parent_id=root.node_id, ordinal=ordinal,
                span=(start, cursor), rungs={Rung.FULL: block},
            ))
            ordinal += 1
        return _finish(artifact_id, provenance, self.fidelity, nodes)


class MarkdownAdapter:
    """ATX headings as containment. Stdlib only -- no markdown library needed to
    recover the one thing the tree cares about.

    Heading LEVELS, not document order, define nesting, and levels skip in real
    documents (an `##` followed by `####`). A stack keyed on level handles that
    without inventing intermediate nodes: the `####` simply becomes a child of
    the `##`, which is what the author meant.

    Content before the first heading is a preamble node, not dropped. Losing it
    silently is the classic markdown-parsing bug, and it is usually the abstract.

    A `#` line inside a fenced code block is code, not a heading -- a shell or
    Python comment. Read as a heading, `# Install` in a bash block became a
    level-1 section that every later `##` nested under.
    """

    name = "markdown"
    fidelity = "structural"
    _HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
    # CommonMark §4.5: three or more backticks or tildes, indented at most three
    # spaces. What follows an opening fence is its info string.
    _FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")

    def handles(self, kind: str) -> bool:
        return kind.lower() in {"markdown", "md", "text/markdown", ".md"}

    @classmethod
    def _fenced(cls, text: str) -> list[tuple[int, int]]:
        """[start, end) of every fenced code block in `text`.

        A fence closes on a line of the same character, at least as long as the
        opening, with nothing after it. One that never closes runs to the end of
        the document, as CommonMark has it. A backtick run whose info string
        holds a backtick is not a fence: "```x``` ..." opening a line is inline
        code, and taking it for a fence would hide every heading after it.
        """
        spans: list[tuple[int, int]] = []
        start: int | None = None
        opening = ""
        pos = 0
        for line in text.split("\n"):
            m = cls._FENCE.fullmatch(line.rstrip("\r"))
            if m:
                run, rest = m.group(1), m.group(2)
                if start is None:
                    if not (run[0] == "`" and "`" in rest):
                        start, opening = pos, run
                elif run[0] == opening[0] and len(run) >= len(opening) and not rest.strip():
                    spans.append((start, pos + len(line)))
                    start = None
            pos += len(line) + 1
        if start is not None:
            spans.append((start, len(text)))
        return spans

    def parse(self, artifact_id: str, source, provenance: Provenance) -> ArtifactTree:
        text = _require_text(source, self.name)
        root = Node(f"{artifact_id}:root", artifact_id, "document",
                    title=provenance.source_id,
                    rungs={Rung.IDENTIFIERS: provenance.source_id})
        nodes = [root]
        fenced = self._fenced(text)
        matches = [m for m in self._HEADING.finditer(text)
                   if not any(a <= m.start() < b for a, b in fenced)]

        preamble_end = matches[0].start() if matches else len(text)
        preamble = text[:preamble_end]
        counter = 0
        if preamble.strip():
            nodes.append(Node(
                node_id=f"{artifact_id}:n{counter}", artifact_id=artifact_id,
                kind="preamble", parent_id=root.node_id, ordinal=0,
                span=(0, preamble_end), rungs={Rung.FULL: preamble.strip()},
            ))
            counter += 1

        # level -> node_id of the most recent heading at that level
        stack: dict[int, str] = {}
        # Seeded past the preamble when there is one: otherwise the preamble and
        # the first top-level heading both claim ordinal 0 under the root, and
        # sibling order is then decided by node_id tiebreak rather than by the
        # document. Correct today by accident, wrong the moment ids change.
        sibling_ordinals: dict[str, int] = {root.node_id: counter}
        for i, m in enumerate(matches):
            level, title = len(m.group(1)), m.group(2).strip()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.start():end]

            parent = root.node_id
            for lvl in sorted((l for l in stack if l < level), reverse=True):
                parent = stack[lvl]
                break

            ordinal = sibling_ordinals.get(parent, 0)
            sibling_ordinals[parent] = ordinal + 1

            node_id = f"{artifact_id}:n{counter}"
            counter += 1
            nodes.append(Node(
                node_id=node_id, artifact_id=artifact_id, kind="section",
                title=title, parent_id=parent, ordinal=ordinal,
                span=(m.start(), end),
                # FULL from the span, IDENTIFIERS from the title. Both free.
                # SUMMARY is a summariser's job, at ingest, not here.
                rungs={Rung.FULL: body.strip(), Rung.IDENTIFIERS: title},
            ))
            stack[level] = node_id
            # A deeper heading later cannot nest under a sibling that has closed.
            for deeper in [l for l in stack if l > level]:
                del stack[deeper]

        return _finish(artifact_id, provenance, self.fidelity, nodes)


class HtmlAdapter:
    """HTML headings as containment. Stdlib only -- html.parser recovers h1-h6,
    which is the one thing the tree needs, without a parsing library.

    Worth doing rather than letting HTML fall through to GenericTextAdapter:
    the fallback would flatten a documentation site into blank-line blocks and
    throw away a hierarchy the document actually states. Tag-stripping to plain
    text, which is what RE's web_docs chunker does, is right for retrieval and
    lossy for structure -- these are the two different axes the whole tree
    exists to keep apart.

    Reuses tree_from_items(), so HTML, PDF and any other heading-and-body
    format share ONE containment algorithm. Three implementations of
    "headings nest by level, and levels skip" would be three places to fix the
    same bug.
    """

    name = "html"
    fidelity = "structural"
    _SKIP = {"script", "style", "noscript"}
    # Block elements that end a text run. Without these, everything between two
    # headings accumulates into ONE node: a 170KB Javadoc class index collapsed
    # to 4 nodes with a single 27KB text blob, which a packer cannot cut at all.
    # Measured on real pages -- prose hides this, tables and lists do not.
    #
    # `td` is deliberately absent: a node per cell is finer than any packer
    # needs and would bury a table's shape in its contents. A row is the unit.
    _BLOCKS = {"p", "li", "tr", "dt", "dd", "pre", "blockquote", "figcaption"}

    # Safety net for markup these tags do not describe. Modern Javadoc renders
    # its class index as nested <div>s, so the tag set above left a 170KB page
    # as ONE 27,229-character node -- unusable for budgeting. Adding `div` to
    # the set fixes that page and ruins every other: 755 nodes with a MEDIAN of
    # 32 characters, fragments rather than units.
    #
    # So the tag set stays conservative and handles semantics, and this cap
    # handles the pathological case. 4000 characters is above the largest node
    # any well-formed page here produced (460) and well below the blob it
    # exists to break up. A capped split is a worse boundary than a real tag,
    # which is why it is a limit and not the mechanism.
    _MAX_RUN_CHARS = 4000

    def handles(self, kind: str) -> bool:
        return kind.lower() in {"html", "htm", ".html", ".htm", "text/html", "web"}

    def parse(self, artifact_id: str, source, provenance: Provenance) -> ArtifactTree:
        from html.parser import HTMLParser

        from trellis_artifact_tree.adapters_pdf import DocItem, tree_from_items

        text = _require_text(source, self.name)
        items: list[DocItem] = []

        class _Collector(HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=True)
                self.heading_level: int | None = None
                self.skipping = 0
                self.buf: list[str] = []

            def _flush_text(self, label: str = "text") -> None:
                body = " ".join(" ".join(self.buf).split())
                self.buf = []
                if body:
                    items.append(DocItem(label=label, text=body))

            def handle_starttag(self, tag, attrs):
                if tag in HtmlAdapter._SKIP:
                    self.skipping += 1
                elif len(tag) == 2 and tag[0] == "h" and tag[1].isdigit():
                    self._flush_text()
                    self.heading_level = int(tag[1])
                    self.buf = []
                elif tag in HtmlAdapter._BLOCKS and self.heading_level is None:
                    # Flush on the way IN as well as out: unclosed <li> and <p>
                    # are legal HTML and common in generated pages, so waiting
                    # for the end tag loses the boundary entirely.
                    self._flush_text(label="list_item" if tag == "li" else "text")

            def handle_endtag(self, tag):
                if tag in HtmlAdapter._SKIP and self.skipping:
                    self.skipping -= 1
                elif tag in HtmlAdapter._BLOCKS and self.heading_level is None:
                    self._flush_text(label="list_item" if tag == "li" else "text")
                elif self.heading_level and len(tag) == 2 and tag[0] == "h":
                    title = " ".join(" ".join(self.buf).split())
                    self.buf = []
                    if title:
                        items.append(DocItem(
                            label="section_header", text=title, level=self.heading_level,
                        ))
                    self.heading_level = None

            def handle_data(self, data):
                if self.skipping:
                    return
                self.buf.append(data)
                if self.heading_level is not None:
                    return
                # Split, do not merely flush. A parser hands back one data
                # callback per text run, so an oversized run arrives WHOLE:
                # flushing at the boundary still emits the whole thing as one
                # node, and the cap silently does nothing. Found by a test that
                # fed 20,000 characters in a single chunk.
                cap = HtmlAdapter._MAX_RUN_CHARS
                while sum(len(b) for b in self.buf) > cap:
                    joined = " ".join(" ".join(self.buf).split())
                    if len(joined) <= cap:
                        self.buf = [joined]
                        break
                    cut = joined.rfind(" ", 0, cap)          # never mid-word
                    cut = cut if cut > cap // 2 else cap
                    items.append(DocItem(label="text", text=joined[:cut].strip()))
                    self.buf = [joined[cut:]]

        collector = _Collector()
        collector.feed(text)
        collector._flush_text()
        return tree_from_items(artifact_id, items, provenance, self.fidelity)


class AdapterRegistry:
    """Resolves a source kind to an adapter, falling back rather than failing.

    resolve() never raises and never returns None: an unknown kind is a normal
    condition, not an error, and the caller should not have to write the
    fallback branch every time.
    """

    def __init__(self, adapters: list[Adapter] | None = None,
                 fallback: Adapter | None = None) -> None:
        self._adapters = (
            list(adapters) if adapters is not None
            else [MarkdownAdapter(), HtmlAdapter()]
        )
        self._fallback = fallback or GenericTextAdapter()

    def register(self, adapter: Adapter) -> None:
        """Later registrations win: an app registering a richer markdown adapter
        should not have to unregister the built-in one first."""
        self._adapters.insert(0, adapter)

    def resolve(self, kind: str) -> Adapter:
        for adapter in self._adapters:
            if adapter.handles(kind):
                return adapter
        return self._fallback

    def parse(self, artifact_id: str, kind: str, source,
              provenance: Provenance) -> ArtifactTree:
        return self.resolve(kind).parse(artifact_id, source, provenance)
