"""Deterministic data analysis over user-supplied rows.

Pure computation: no model, no network, no hidden state. Every function takes
a list of row mappings and produces a reproducible result, or raises a clear
``ValueError`` for an input that cannot be computed honestly (an empty table,
a column that holds no numeric values). It never fabricates a number for
missing data.
"""

from .analysis import describe, detect_duplicates, group_sum, load_workbook_rows, missing_values

__all__ = ["describe", "detect_duplicates", "group_sum", "load_workbook_rows", "missing_values"]
