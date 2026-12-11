"""trellis-layout: a compatibility shim over pyegeria.layout (pyegeria 6.3.11 and later), plus trellis's own layout profiles.

The recognizer and the shipped profiles live in pyegeria. ``trellis_layout.recognizer.<module>`` still imports (each is
pyegeria's own module), and ``python -m trellis_layout.recognizer.<module>`` still runs. ``TRELLIS_PROFILES_DIR`` holds the
profiles that belong to this workspace (its own worktree folder names); pass it as an extra folder:
``available_profiles(extra_dirs=[TRELLIS_PROFILES_DIR])``. This module imports none of the recognizer.
"""
from pathlib import Path

__version__ = "0.2.0"

#: trellis's own layout profiles (trellis-worktree-copies, trellis-workspace): not pyegeria's shipped ones.
TRELLIS_PROFILES_DIR = Path(__file__).resolve().parent / "trellis_profiles"
