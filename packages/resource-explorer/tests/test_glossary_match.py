"""Q-0087, the comparison: each reason a term is suggested for a column, and what must not be suggested."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from resource_explorer import glossary_match as gm
from resource_explorer.glossary_match import CLASS, NEAR, SAME, TABLE, Column, Term

NAME = Term("t-name", "Customer Name", aliases=("client name",), abbreviation="CNM")
EMAIL = Term("t-email", "Email Address", class_guids=frozenset({"dc-email"}))


def kinds(column, *terms):
    return {s.term: [r["kind"] for r in s.reasons] for s in gm.suggest([column], terms or (NAME, EMAIL))}


@pytest.mark.parametrize("name", ["customer_name", "customerName", "CUSTOMER NAME", "customername", "Client-Name", "cnm"])
def test_the_same_name_alias_or_abbreviation(name):
    assert kinds(Column("c", name)) == {"t-name": [SAME]}


@pytest.mark.parametrize("name", ["names_customer", "customer_names", "customers_name", "name_client"])
def test_other_order_or_plural(name):
    assert kinds(Column("c", name)) == {"t-name": [NEAR]}


@pytest.mark.parametrize("table", ["customer", "customers", "Customer"])
def test_table_and_column_together(table):
    assert kinds(Column("c", "name", table=table)) == {"t-name": [TABLE]}


def test_a_data_class_linked_to_the_term_or_with_its_name():
    linked = gm.suggest([Column("c", "contact", classes=(("dc-email", "E-mail"),))], [EMAIL])
    assert linked[0].reasons == ({"kind": CLASS, "words": "matches the data class E-mail, which Egeria links to this term"},)
    assert kinds(Column("c", "contact", classes=(("another", "email address"),))) == {"t-email": [CLASS]}
    assert kinds(Column("c", "email_address", classes=(("dc-email", "Email Address"),))) == {"t-email": [SAME, CLASS]}


@pytest.mark.parametrize("column", [
    Column("c", "customer_id"), Column("c", "customer"), Column("c", "name"), Column("c", "name", table="orders"),
    Column("c", "customer_name_2"), Column("c", "123"), Column("c", ""), Column("c", "contact", classes=(("another", "Phone"),))])
def test_sharing_only_some_words_is_not_enough(column):
    assert kinds(column) == {}


def test_the_design_notes_worked_example():
    terms = [NAME, EMAIL, Term("t-date", "Order Date"), Term("t-customer", "Customer")]
    columns = [Column("customer.name", "name", "customer"), Column("customer.contact", "contact", "customer", (("dc-email", "Email Address"),)),
               Column("orders.order_date", "order_date", "orders"), Column("orders.customer_id", "customer_id", "orders")]
    assert [(s.column, s.term) for s in gm.suggest(columns, terms)] == [
        ("customer.name", "t-name"), ("customer.contact", "t-email"), ("orders.order_date", "t-date")]


def test_two_terms_with_one_name_are_both_suggested_in_the_terms_order():
    a, b = Term("a", "Customer Name"), Term("b", "customer name")
    assert [s.term for s in gm.suggest([Column("c", "customer_name")], [b, a])] == ["b", "a"]


def test_a_term_with_no_usable_name_is_never_suggested():
    assert gm.suggest([Column("c", "--"), Column("d", "x")], [Term("t", ""), Term("u", "--", abbreviation="1")]) == []


@pytest.mark.parametrize("word, one", [("addresses", "address"), ("cities", "city"), ("status", "status"), ("boxes", "box"),
                                       ("names", "name"), ("address", "address"), ("analysis", "analysis"), ("gas", "gas")])
def test_singular(word, one):
    assert gm.singular(word) == one


def test_it_imports_nothing_from_resource_explorer():
    tree = ast.parse(Path(gm.__file__).read_text())
    names = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + [
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not [n for n in names if n.startswith(("resource_explorer", "pyegeria"))]
