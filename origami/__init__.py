"""Origami Protocol: fold/unfold data along crease patterns.

>>> from origami import fold, unfold
>>> pattern = {"type": "object", "fields": {"id": "int", "name": "str"}}
>>> unfold(fold({"id": 7, "name": "crane"}, pattern), pattern)
{'id': 7, 'name': 'crane'}
"""

from .core import FoldError, UnfoldError, fold, unfold

__version__ = "0.1.0"

__all__ = ["fold", "unfold", "FoldError", "UnfoldError", "__version__"]
