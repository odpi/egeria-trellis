"""The add-on's manifest. The need is read from the environment when Resource Explorer starts, so it is published with
the declaration (what the declaration says is what the code reads): set it, then restart."""
import os

from trellis_analytics.declaration import (AbsenceSentences, ConfidenceDeclaration, Declaration,
                                           MeasureDeclaration)
from trellis_analytics.manifest import StepManifest

from od_usable import __version__

MANIFEST = StepManifest(
    name="od_usable",
    display_name="Could We Use It?",
    function="od_usable.step.run",
    description=("How much of this could we really use? Each open dataset of the list against your need: usable, "
                 "usable in part, not usable (with the ground) or could not tell (with the reason). The period and "
                 "places are what the data showed where it was profiled, else what the publisher states, marked. "
                 "Reads what Resource Explorer stored only: no portal call."),
    returns="one result per dataset and one roll-up for the work list",
    source="ods",
    version=__version__,
    resource_types=["open_data"],
    subject="set",
    credential_tier="none",
    inputs=["ods"],
    stage="assessment",
    perspectives=["Consumer", "Data Expert"],
    purposes=["Assess", "Select"],
    family="Fitness",
    tags=["open data", "fitness", "set"],
    request_type="re-od-usable",
    parameters={"need_period": os.environ.get("OD_USABLE_NEED_PERIOD", ""),
                "need_places": os.environ.get("OD_USABLE_NEED_PLACES", ""),
                "need_commercial": os.environ.get("OD_USABLE_NEED_COMMERCIAL", "")},
    declaration=Declaration(
        result_kind="measure",
        measures=[MeasureDeclaration(name="od_usable", unit="verdict against the need", as_of="asOf",
                                     value_field="Verdict")],
        absence=AbsenceSentences(
            not_measured="Not established: no need is set, or what the dataset covers could not be told; the reason says which.",
            not_permitted="Not established: Resource Explorer could not give the add-on this dataset's facts.",
            not_applicable="Not applicable: only open datasets are judged.",
            nothing_found="Measured: nothing of the dataset meets the need."),
        confidence=ConfidenceDeclaration(form="measured"),
        scope="resource",
    ),
)
