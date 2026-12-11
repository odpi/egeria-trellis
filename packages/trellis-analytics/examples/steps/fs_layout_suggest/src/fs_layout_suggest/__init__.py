"""fs_layout_suggest: which layout profiles fit the file system, suggested from its names (RE layout L2)?

The package holds the code (`step.run`) and its manifest (`manifest.MANIFEST`) and nothing else: no Egeria, no
storage, no credentials. The ranking is pyegeria.layout's `suggest`; this runs it over the walk's rows.
"""
__version__ = "0.1.0"
