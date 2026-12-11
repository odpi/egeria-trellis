"""trellis-layout shim: this module IS ``pyegeria.layout.drift`` (pyegeria 6.3.11 and later).

The recognizer moved into pyegeria (Stage B). Importing ``trellis_layout.recognizer.drift`` (or ``recognizer.drift``
with this folder on sys.path) gives pyegeria's own module object, private names included, so existing callers keep
working. ``python -m trellis_layout.recognizer.drift`` still runs its command line.
"""
import sys as _sys

from pyegeria.layout import drift as _target

if __name__ == "__main__":
    _sys.exit(_target.main())
_sys.modules[__name__] = _target
