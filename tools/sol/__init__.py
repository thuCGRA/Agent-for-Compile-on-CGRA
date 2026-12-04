"""Canonical solution / report objects shared by every mapper front-end.

The point of this package is that "a mapping" stops being whichever file a
particular tool happened to write.  Everything that can propose a solution
speaks :class:`schema.Solution`; everything that can score one goes through
``evaluate.py``.  See docs/12-interface.md.
"""
