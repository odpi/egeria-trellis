"""The step's manifest: the wrapper's declaration. Its version is the package's."""
from trellis_analytics.declaration import (AbsenceSentences, AnnotationDeclaration, ConfidenceDeclaration,
                                           Declaration, ExtentDeclaration, MeasureDeclaration)
from trellis_analytics.manifest import StepManifest

from fs_layout_conformance import __version__

MANIFEST = StepManifest(
    name="fs_layout_conformance",
    display_name="File System Layout Conformance",
    function="fs_layout_conformance.step.run",
    description=("Whether the file system's names follow the layout profiles its owner chose, from the names and sizes "
                 "on Resource Explorer's newest walk: per profile, how many checked items conform, which checks found "
                 "something, and a few example paths. A profile that declares no conformance checks is recognised "
                 "only, never scored, and a layout that does not start at this folder is not checked here. Opens no file, and running it publishes nothing. With no profile chosen, or no walk, it is "
                 "shown as \"not measured\", never as conforming."),
    returns="a ResourceProfileAnnotation of the conformance per chosen profile, with its envelope",
    source="ods",
    version=__version__,
    resource_types=["filesystem"],
    annotation_type="ResourceProfileAnnotation",
    credential_tier="none",
    inputs=["ods"],
    measures=["fs_layout_conformance"],
    stage="assessment",
    perspectives=["Data Expert", "Steward", "Architecture"],
    questions=[],
    purposes=["Select", "Explore"],
    family="Structure",
    tags=["file system", "layout", "conformance"],
    request_type="re-fs-layout-conformance",
    nothing_to_derive_guard="survey-completed",
    declaration=Declaration(
        result_kind="measure",
        measures=[
            MeasureDeclaration(name="fs_layout_conformance", unit="chosen profiles checked", as_of="asOf",
                               value_field="Profiles Checked",
                               annotation=AnnotationDeclaration(type="ResourceProfileAnnotation"))],
        absence=AbsenceSentences(
            not_measured=("Not measured: no layout profile is chosen for this file system, or no walk has kept "
                          "per-file rows, or no chosen layout starts at this folder, so nothing could be checked."),
            not_permitted="Not permitted: the walk could not list these folders, so their names are not held.",
            not_applicable="Not applicable: layout conformance is measured for file systems only.",
            nothing_found="Measured: the newest walk holds no files, so there is nothing to check."),
        extents=[ExtentDeclaration(
            name="layout_conformance",
            fields=["scope", "Profiles Chosen", "Profiles Checked", "Findings", "Profiles", "asOf"],
            rows=1, order="the chosen profiles, in id order",
            truncation="{shown} of {total} results shown", token_cost=400,
            citation="{analysis} · {scope} · as of {as_of}")],
        # Names matched against the profile's rules and counted exactly.
        confidence=ConfidenceDeclaration(form="measured"),
        scope="resource",
    ),
)
