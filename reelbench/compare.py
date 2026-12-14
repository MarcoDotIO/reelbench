"""Row-by-row comparison of result sets from different engines.

Drivers return different Python types for the same SQL value: PostgreSQL's
numeric arrives as Decimal, SQLite's REAL as float, MongoDB's int32 as int.
Values are normalized before comparison, and floating-point columns are
compared with a tolerance because engines add numbers in different orders.
"""
import math
from dataclasses import dataclass
from decimal import Decimal


@dataclass
class Comparison:
    equal: bool
    detail: str = ""


def normalize(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


def as_tuples(rows, columns):
    return [tuple(normalize(row.get(column)) for column in columns) for row in rows]


def same_value(a, b, rel_tol=1e-9, abs_tol=1e-9):
    if a is None or b is None:
        return a is b
    numeric = (int, float)
    if isinstance(a, numeric) and isinstance(b, numeric) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)
    return a == b


def compare(expected, actual, columns):
    """Compare two ordered result sets (lists of dicts) over ``columns``."""
    left, right = as_tuples(expected, columns), as_tuples(actual, columns)
    if len(left) != len(right):
        return Comparison(False, f"row count {len(right)} != expected {len(left)}")
    for i, (a_row, b_row) in enumerate(zip(left, right)):
        for column, a, b in zip(columns, a_row, b_row):
            if not same_value(a, b):
                return Comparison(False, f"row {i} column {column}: {b!r} != expected {a!r}")
    return Comparison(True, f"{len(left)} rows match")
