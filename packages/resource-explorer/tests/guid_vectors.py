"""Shared GUID test vectors: what counts as an Egeria GUID where a value may be a GUID or a name.

The expected answers follow pyegeria 6.3.7's `is_guid_reference` (pyegeria/core/utils.py): a UUID, plain or after ONE
type name (a letter, then letters or digits) and a hyphen, the whole value after strip(), any case.
"""
from __future__ import annotations

U = "3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b"

ACCEPT = [
    U,
    U.upper(),
    f" {U} ",
    f"{U}\n",
    f"FileFolder-{U}",
    f"FILEFOLDER-{U}",
    f"filefolder-{U}",
    f"Glossary2-{U}",
]

REJECT = [
    f"9Folder-{U}",               # a type name starts with a letter
    f"File_Folder-{U}",
    f"Run-Extract-{U}",           # a name that ends in a UUID is a name
    f"FileFolder{U}",             # missing hyphen
    f"FileFolder--{U}",
    f"-{U}",
    f"{U}-extra",                 # extra suffix
    f"{U}ab",
    f"FileFolder-{U}-x",
    f"File Folder-{U}",
    U.replace("3f", "3g", 1),     # not hex
    U[:-1],                       # one character short
    "Glossary::name",             # a qualified name
    "",
    "   ",
    None,
]
