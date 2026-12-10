"""The step's manifest: the wrapper's declaration. Its version is the package's."""
from trellis_analytics.declaration import (
                                           AbsenceSentences,
                                           AnnotationDeclaration,
                                           ConfidenceDeclaration,
                                           Declaration,
                                           ExtentDeclaration,
                                           MeasureDeclaration,
)
from trellis_analytics.manifest import StepManifest

from fs_layout_suggest import __version__

MANIFEST = StepManifest(
    name="fs_layout_suggest",
    display_name="File System Layout Suggestions",
    function="fs_layout_suggest.step.run",
    description=("Which layout profiles fit the file system, suggested from the names on Resource Explorer's newest "
                 "walk: up to three, each with how well it fits and the reasons, ready to choose with one click. "
                 "Nothing is chosen until the owner chooses it. Opens no file and publishes no name. With no walk it "
                 "is shown as \"not measured\", never as nothing fitting."),
    returns="a ResourceProfileAnnotation of the suggested layout profiles, with its envelope",
    source="ods",
    version=__version__,
    resource_types=["filesystem"],
    annotation_type="ResourceProfileAnnotation",
    credential_tier="none",
    inputs=["ods"],
    measures=["fs_layout_suggest"],
    stage="assessment",
    perspectives=["Data Expert", "Steward", "Architecture"],
    questions=[],
    purposes=["Select", "Explore"],
    family="Structure",
    tags=["file system", "layout", "suggest"],
    request_type="re-fs-layout-suggest",
    nothing_to_derive_guard="survey-completed",
    declaration=Declaration(
        result_kind="measure",
        measures=[
            MeasureDeclaration(name="fs_layout_suggest", unit="layout profiles suggested", as_of="asOf",
                               value_field="Profiles Suggested",
                               annotation=AnnotationDeclaration(type="ResourceProfileAnnotation"))],
        absence=AbsenceSentences(
            not_measured=("Not measured: no walk has kept per-file rows, or the walk holds more files than this step "
                          "reads, so there were no names to suggest from."),
            not_permitted="Not permitted: the walk could not list these folders, so their names are not held.",
            not_applicable="Not applicable: layout suggestions are made for file systems only.",
            nothing_found=("Suggested from names: no profile fits these names (generic hides build output only), or "
                           "the newest walk holds no files.")),
        extents=[ExtentDeclaration(
            name="layout_suggestions",
            fields=["scope", "Profiles Suggested", "Suggestions", "Fallback", "Not Suggested Yet", "asOf"],
            rows=1, order="suggest's own order: a composition or the workspace precedence first, then by score",
            truncation="{shown} of {total} results shown", token_cost=300,
            citation="{analysis} · {scope} · as of {as_of}")],
        # A ranking by named signals over names: a suggestion, counted exactly, never a detection.
        confidence=ConfidenceDeclaration(form="measured"),
        scope="resource",
    ),
)
