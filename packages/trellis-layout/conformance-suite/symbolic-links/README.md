# symbolic-links

Symbolic links: a link to a directory that matches a segment with children, a link to a file, and a link to a directory that matches nothing.

A link is an entry checked by its name (its type is the target's: a link to a directory is a directory), and is never descended, so current/run.json is not reported missing. The unmatched one is UNEXPECTED_DIRECTORY.

Gaps: row 8.

Source of expected.json: derived by reading Egeria's DirectoryLayout.validate; not yet run on an Egeria platform.
