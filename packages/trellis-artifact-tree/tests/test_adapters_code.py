"""Code adapter — containment is stated by the grammar, not inferred."""
from __future__ import annotations

import pytest

from trellis_artifact_tree.adapters_code import CodeAdapter
from trellis_artifact_tree.model import Provenance, Rung

pytest.importorskip("tree_sitter")
pytest.importorskip("tree_sitter_python")

PROV = Provenance(source_kind="repo", source_id="a.py", fetched_at="t")

PY = """class A:
    def m(self):
        pass
    def n(self):
        pass

def top():
    return 1
"""


class TestPythonContainment:
    def _tree(self):
        return CodeAdapter().parse("x", PY, PROV, kind="py")

    def test_methods_nest_under_their_class(self):
        t = self._tree()
        by = {n.title: n for n in t.nodes if n.title}
        assert by["m"].parent_id == by["A"].node_id
        assert by["n"].parent_id == by["A"].node_id

    def test_module_level_function_is_a_sibling_of_the_class(self):
        t = self._tree()
        by = {n.title: n for n in t.nodes if n.title}
        assert by["top"].parent_id == t.root.node_id
        assert by["A"].parent_id == t.root.node_id

    def test_sibling_ordinals_follow_source_order(self):
        t = self._tree()
        by = {n.title: n for n in t.nodes if n.title}
        assert by["m"].ordinal < by["n"].ordinal
        assert by["A"].ordinal < by["top"].ordinal

    def test_only_declarations_are_tracked(self):
        """A tree containing every AST node would be an AST. A packer has no
        use for a rung boundary at an if-statement."""
        t = self._tree()
        assert {n.kind for n in t.nodes} == {"module", "class", "function"}

    def test_free_rungs_only(self):
        t = self._tree()
        cls = next(n for n in t.nodes if n.title == "A")
        assert cls.rungs[Rung.IDENTIFIERS] == "A"
        assert "def m" in cls.rungs[Rung.FULL]
        assert Rung.SUMMARY not in cls.rungs

    def test_spans_point_into_the_source(self):
        t = self._tree()
        cls = next(n for n in t.nodes if n.title == "A")
        assert PY[cls.span[0]:cls.span[1]].startswith("class A")


class TestOtherLanguages:
    def test_java(self):
        t = CodeAdapter().parse("y", "public class Foo { void bar() {} }", PROV, kind="java")
        assert [(n.kind, n.title) for n in t.nodes if n.title != "a.py"] == [
            ("class", "Foo"), ("method", "bar"),
        ]

    def test_javascript(self):
        pytest.importorskip("tree_sitter_javascript")
        t = CodeAdapter().parse("z", "class C { m() {} }\nfunction f() {}", PROV, kind="js")
        kinds = [(n.kind, n.title) for n in t.nodes if n.kind != "module"]
        assert ("class", "C") in kinds and ("function", "f") in kinds


GO = """package shapes

// Shape is anything with an area.
type Shape interface {
\tArea() float64
}

type (
\tPoint struct{ X, Y int }
\tID    = string
)

type Circle struct{ R float64 }

func (c *Circle) Area() float64 { return 3.14 * c.R * c.R }

func (c Circle) String() string { return "circle" }

func (*Circle) Reset() {}

func (l *List[T]) Push(v T) {}

func New() *Circle {
\ttype scratch struct{}
\treturn &Circle{}
}
"""


class TestGoContainment:
    """Go declares a method outside its type. Containment stays what the source
    states -- the method is a sibling of its type -- and the receiver goes in
    the method's title instead."""

    def _tree(self):
        pytest.importorskip("tree_sitter_go")
        return CodeAdapter().parse("g", GO, PROV, kind="go")

    def _by_title(self, t):
        return {n.title: n for n in t.nodes if n.kind != "module"}

    def test_declarations_in_source_order(self):
        assert [(n.kind, n.title) for n in self._tree().nodes if n.kind != "module"] == [
            ("type", "Shape"), ("method", "Area"),
            ("type", "Point"), ("type", "ID"),
            ("type", "Circle"),
            ("method", "Circle.Area"), ("method", "Circle.String"),
            ("method", "Circle.Reset"), ("method", "List.Push"),
            ("function", "New"), ("type", "scratch"),
        ]

    def test_a_method_is_a_sibling_of_its_type_and_named_by_its_receiver(self):
        t = self._tree()
        by = self._by_title(t)
        assert by["Circle"].parent_id == t.root.node_id
        assert by["Circle.Area"].parent_id == t.root.node_id
        assert by["Circle.Area"].rungs[Rung.IDENTIFIERS] == "Circle.Area"
        assert by["Circle.Area"].rungs[Rung.FULL].startswith("func (c *Circle) Area()")

    def test_interface_methods_nest_under_their_interface(self):
        """Unlike a method declaration, an interface's method list IS inside
        the type, so it nests -- and needs no receiver in its title."""
        by = self._by_title(self._tree())
        assert by["Area"].parent_id == by["Shape"].node_id

    def test_a_grouped_type_declaration_yields_one_node_per_type(self):
        t = self._tree()
        by = self._by_title(t)
        assert by["Point"].parent_id == by["ID"].parent_id == t.root.node_id
        assert by["Point"].ordinal + 1 == by["ID"].ordinal

    def test_a_type_declared_inside_a_function_nests_under_it(self):
        by = self._by_title(self._tree())
        assert by["scratch"].parent_id == by["New"].node_id

    def test_a_receiver_with_no_name_to_read_leaves_the_bare_name(self):
        pytest.importorskip("tree_sitter_go")
        t = CodeAdapter().parse("g", "package p\nfunc () Orphan() {}\n", PROV, kind="go")
        assert [(n.kind, n.title) for n in t.nodes if n.kind != "module"] == [
            ("method", "Orphan"),
        ]


class TestContract:
    def test_handles_known_extensions(self):
        a = CodeAdapter()
        assert a.handles("py") and a.handles(".java") and a.handles("JS")
        assert a.handles(".go") and a.handles("golang")
        assert not a.handles("pdf") and not a.handles("markdown")

    def test_bytes_are_accepted(self):
        t = CodeAdapter().parse("x", PY.encode(), PROV, kind="py")
        assert any(n.title == "A" for n in t.nodes)

    def test_wrong_type_fails_loudly(self):
        with pytest.raises(TypeError):
            CodeAdapter().parse("x", 42, PROV, kind="py")

    def test_unsupported_language_is_explicit(self):
        with pytest.raises(ValueError, match="unsupported language"):
            CodeAdapter().parse("x", "code", PROV, kind="cobol")

    def test_empty_source_still_yields_a_valid_tree(self):
        t = CodeAdapter().parse("x", "", PROV, kind="py")
        assert len(t.nodes) == 1 and t.root.kind == "module"
