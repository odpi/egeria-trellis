# hidden-role-unexpected

A file whose trellis role is hidden by relevance (a .log file is runtime-output in generic-relevance) and is not allowed where it is.

Relevance cannot hide an entry from the parity path: stray.log is UNEXPECTED_FILE. (RE's own conformance() does not see it; that measure is unchanged.)

Gaps: row 12.

Source of expected.json: derived by reading Egeria's DirectoryLayout.validate; not yet run on an Egeria platform.
