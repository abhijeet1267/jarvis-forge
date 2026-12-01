"""Contextual transformation layer for explicitly-selected text.

See :mod:`jarvis.context.selected` for the ``Explain / Summarize / Rewrite /
Translate / Extract`` actions. This package never reads the clipboard or the
screen: the caller must supply the selection explicitly.
"""

from .selected import ACTIONS, SelectionError, transform_selection

__all__ = ["ACTIONS", "SelectionError", "transform_selection"]
