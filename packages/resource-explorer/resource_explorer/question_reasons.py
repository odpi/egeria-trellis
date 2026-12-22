"""Why Resource Explorer cannot answer a catalogued question, in a reader's words.

The question catalog's own note ("GAP: ...", "MIXED: ...", design references, table and field names) is written for the
people who build the answers, so it is not shown. A question with something more useful to say than its kind does says it
here, by id and, where the answer differs, by resource type."""
from __future__ import annotations

#: {question id: words, or {resource type: words}}. A type that is not named gets its kind's words.
_BY_QUESTION: dict[str, str | dict[str, str]] = {
    "Q-0003": {
        "database": "Who administers it is measured: the Context tab shows the owner role the database records. "
                    "Who is accountable for it is for a person to record, in Enrichment.",
        "filesystem": "Who owns it and who administers it are for a person to record, in Enrichment. No survey reads either.",
    },
    "Q-0011": "Resource Explorer does not compare this resource with the others here yet.",
    "Q-0016": "The cost is for a person to record, in Enrichment. No survey reads it.",
    "Q-0018": "Resource Explorer does not read the change log or release notes for this yet.",
    "Q-0025": "Whether you have the skills is for a person to say, in Enrichment. No survey reads it.",
    "Q-0029": "Whether it fits is for a person to say, in Enrichment. No survey reads it.",
    "Q-0030": {
        "database": "The license is for a person to record, in Enrichment. No survey reads it for a database.",
        "filesystem": "The license is for a person to record, in Enrichment. No survey reads it for a file system.",
    },
    "Q-0033": "Resource Explorer does not look for model cards or dataset licenses yet.",
    "Q-0054": "Resource Explorer tests this for file systems only, so far.",
    "Q-0055": "No survey reads where this is located or which jurisdiction applies.",
    "Q-0056": "Resource Explorer does not work out which dates this data covers yet.",
    "Q-0057": "Resource Explorer does not read restrictions such as governance zones back from Egeria for this yet.",
    "Q-0058": "Resource Explorer does not check readiness as a data product yet.",
    "Q-0059": "Resource Explorer does not read subscriptions or requests for this yet.",
    "Q-0064": "No analysis reads the server's version, settings and extensions for this yet.",
    "Q-0066": "When it was last backed up, and whether a restore was tested, are for a person to record, in Enrichment.",
    "Q-0069": "Resource Explorer does not work out what one row of each table stands for here yet.",
    "Q-0070": "Resource Explorer can tell this for databases, not yet for this kind of resource.",
    "Q-0081": "Resource Explorer does not match these columns to reference data yet.",
    "Q-0087": "Resource Explorer does not suggest glossary terms yet.",
    "Q-0098": "Whether it fits is for a person to say, in Enrichment. No survey reads it.",
    "Q-0110": "This is about two databases, not one. Put both in a work list to compare their schemas.",
    "Q-0111": "This is about two databases, not one, and Resource Explorer does not compare their data yet.",
    "Q-0112": "This is about two databases, not one. Put both in a work list to compare their schemas; "
              "Resource Explorer does not compare their data yet.",
}


def reason_for(question_id: str, resource_type: str, otherwise: str) -> str:
    """The question's own words for this resource type, else `otherwise` (its kind's words)."""
    own = _BY_QUESTION.get(question_id) or otherwise
    return own.get(resource_type, otherwise) if isinstance(own, dict) else own
