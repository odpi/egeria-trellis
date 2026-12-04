"""`egeria_ids.is_guid_reference`: Egeria's GUIDs, plain or type-prefixed, with the same answers as pyegeria's own
`is_guid_reference` (pyegeria 6.3.7, pyegeria/core/utils.py)."""
from __future__ import annotations

import pytest
from pyegeria.core.utils import is_guid_reference as pyegeria_is_guid_reference

from resource_explorer.egeria_ids import is_guid_reference
from tests.guid_vectors import ACCEPT, REJECT


@pytest.mark.parametrize("value", ACCEPT)
def test_a_plain_or_type_prefixed_guid_is_accepted(value):
    assert is_guid_reference(value) is True


@pytest.mark.parametrize("value", REJECT)
def test_anything_else_is_not_a_guid(value):
    assert is_guid_reference(value) is False


def test_a_value_that_is_not_a_string_is_not_a_guid():
    assert is_guid_reference(123) is False and is_guid_reference(["x"]) is False


@pytest.mark.parametrize("value", ACCEPT + REJECT + [123])
def test_the_answer_matches_pyegeria(value):
    assert is_guid_reference(value) == pyegeria_is_guid_reference(value)
