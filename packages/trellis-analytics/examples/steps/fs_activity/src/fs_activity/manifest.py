"""The step's manifest: the wrapper's declaration. Its version is the package's."""
from trellis_analytics.declaration import (AbsenceSentences, AnnotationDeclaration, ConfidenceDeclaration,
                                           Declaration, ExtentDeclaration, MeasureDeclaration,
                                           CategoriesDeclaration)
from trellis_analytics.manifest import StepManifest

from fs_activity import __version__

def _activity_map(newest: str, date_field: str) -> dict[str, str]:
    """Where each value goes in Egeria's ResourcePhysicalStatusAnnotation: the newest time to its DATE field, the counts
    under their own names in `resourceProperties` (the bytes walked among them: Egeria's `size` is an INT and is not
    used)."""
    counts = ("Cold Files", "Cold Bytes", "Warm Files", "Hot Files", "Files Walked", "Bytes Walked")
    return {**{c: c for c in counts}, newest: date_field}


MANIFEST = StepManifest(
    name="fs_activity",
    display_name="File Activity",
    function="fs_activity.step.run",
    description=("How long since each file was modified, and since it was read where the mount records access "
                 "times: hot, warm and cold files and bytes, aged at the newest walk's own time, from the per-file "
                 "rows Resource Explorer kept. Opens no file. Where access times were not recorded on the walk or "
                 "the mount does not update them, reads are shown as \"not measured\" (can't tell), never as cold."),
    returns="two ResourcePhysicalStatusAnnotations for the file system (by modification, by access), each with its envelope",
    source="ods",
    version=__version__,
    resource_types=["filesystem"],
    annotation_type="ResourcePhysicalStatusAnnotation",
    credential_tier="none",
    inputs=["ods"],
    measures=["fs_activity", "fs_access_activity"],
    # Assumed (owner to confirm): a week is hot, over a year is cold.
    parameters={"hot_days": 7, "cold_days": 365},
    stage="assessment",
    perspectives=["Steward", "Financial", "Owner"],
    # Q-0107: "Which files has nobody touched for a long time, and which are hot?" (F8)
    questions=["Q-0107"],
    purposes=["Maintain", "Assess"],
    family="Freshness",
    tags=["file system", "activity", "age"],
    request_type="re-fs-activity",
    nothing_to_derive_guard="survey-completed",
    declaration=Declaration(
        result_kind="distribution",
        measures=[
            MeasureDeclaration(name="fs_activity", unit="files not modified for more than {Cold Days} days (cold)",
                               as_of="asOf", value_field="Cold Files",
                               annotation=AnnotationDeclaration(type="ResourcePhysicalStatusAnnotation",
                                                                properties=_activity_map("Newest Modified",
                                                                                         "resourceUpdateTime"))),
            MeasureDeclaration(name="fs_access_activity", unit="files not read for more than {Cold Days} days (cold)",
                               as_of="asOf", value_field="Cold Files",
                               annotation=AnnotationDeclaration(type="ResourcePhysicalStatusAnnotation",
                                                                properties=_activity_map("Newest Access",
                                                                                         "resourceLastAccessedTime")))],
        absence=AbsenceSentences(
            not_measured=("Not measured: no walk has kept per-file rows, or (for reads) access times were not "
                          "recorded on the walk or the mount does not update them, so which files are read cannot "
                          "be told."),
            not_permitted=("Not permitted: the walk could not read these files' times, so no age is held for them."),
            not_applicable="Not applicable: file activity is measured for file systems only.",
            nothing_found="Measured: the walk found no files."),
        extents=[ExtentDeclaration(
            name="activity_bands",
            fields=["scope", "Hot Files", "Warm Files", "Cold Files", "Cold Bytes", "Hot Days", "Cold Days",
                    "Access Possibly Resource Explorer's Own Read", "Newest Modified", "Newest Access", "Bytes Walked",
                    "asOf"],
            rows=2, order="by modification, then by access",
            truncation="{shown} of {total} results shown", token_cost=300,
            citation="{analysis} · {scope} · as of {as_of}")],
        # Times read from the walk's stat and aged exactly; a mount that does not record reads is said, not guessed.
        confidence=ConfidenceDeclaration(form="measured"),
        # A file is hot, warm or cold, never two of them.
        categories=CategoriesDeclaration(exclusive=True),
        scope="resource",
    ),
)
