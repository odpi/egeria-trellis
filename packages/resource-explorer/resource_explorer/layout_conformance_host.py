"""What Resource Explorer adds to the stored result of the `fs_layout_conformance` step, before it is stored (F1 step 2).

The step itself is pure: walk rows and the owner's chosen profiles in, a result out. Two things belong to the host, not
the step, so the step needs no read of the file system's own record and no list of what looks secret:

* **The reach, as recorded at the time of the run.** A result about a copy or a mount says so (a survey never presents
  a copy or a mount as the original); a reach that was never recorded says nothing it cannot know. Only the mode, the
  mount kind and the copy time are stored: never the host or the copy's source.
* **Secret-looking names are never shown.** An example path whose file name looks like it holds a secret
  (`walk_extensions.looks_secret`, the walk's own rule) is counted in its place and shown as a placeholder.

Nothing here reads a file, contacts Egeria or touches the registry.
"""
from __future__ import annotations

import json

from resource_explorer import reach_provenance
from resource_explorer.surveyors.filesystem.walk_extensions import looks_secret

#: The one step this applies to.
STEP = "fs_layout_conformance"
WITHHELD = "(a file with a secret-looking name)"
WITHHELD_FOLDER = "(a folder with a secret-looking name)"
UNAFFECTED = "name and depth checks are unaffected by reach"


def reach_stamp(fs) -> dict[str, str]:
    """The reach as the result stores it: {"Reach Mode", "Mount Kind", "Copied At", "Reach Words"}, strings."""
    mode = reach_provenance.effective_mode(fs)
    mount = reach_provenance._text(fs, "mount_kind")
    at = reach_provenance._text(fs, "copied_at")
    if not mode:
        words = ""
    elif mode == "copy":
        words = f"a copy, not the original{f', taken {at}' if at else ''}; {UNAFFECTED}"
    elif mode == "mount":
        words = f"seen through a mount{f' over {mount}' if mount else ''}; {UNAFFECTED}"
    elif mode == "local":
        words = "local disk"
    else:
        words = {"object": "an object store", "remote_worker": "read by a worker on another host"}.get(mode, mode)
    return {"Reach Mode": mode or "not recorded", "Mount Kind": mount, "Copied At": at, "Reach Words": words}


def withhold_secret_names(blocks: list) -> list:
    """`blocks` (the step's per-profile list) with every example path whose file name looks secret, and every folder named
    as a layout's start with such a name in its path, replaced by the placeholder. The counts are untouched."""
    for b in blocks:
        if b.get("starts_at"):
            b["starts_at"] = [WITHHELD_FOLDER if any(looks_secret(part) for part in str(p).split("/")) else p for p in b["starts_at"]]
        for rule in b.get("rules") or []:
            rule["examples"] = [WITHHELD if looks_secret(str(p).rpartition("/")[2]) else p for p in rule.get("examples") or []]
    return blocks


def apply(annotations, fs) -> None:
    """Stamp each of the step's stored annotations in place: the reach, and the secret-name rule on its examples."""
    stamp = reach_stamp(fs)
    for a in annotations:
        props = a.resource_properties
        if "Profiles" in props:
            try:
                blocks = json.loads(props["Profiles"])
            except ValueError:
                blocks = None
            if isinstance(blocks, list):
                props["Profiles"] = json.dumps(withhold_secret_names(blocks), sort_keys=True)
        props.update(stamp)
