"""A small SQL engine that runs queries over CSV files, using only Python's standard library."""

from .engine import Database, Result
from .errors import SqlError

__all__ = ["Database", "Result", "SqlError"]
__version__ = "0.1.0"
