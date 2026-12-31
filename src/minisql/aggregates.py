"""Functions that turn many rows into one value, such as SUM.

Each is a small class. It gets one value at a time through `add`, and gives the answer in `result`.
NULLs are skipped before they get here.
"""

from __future__ import annotations

import math
from typing import Any

from .values import BIGINT, BOOLEAN, DOUBLE, VARCHAR


class Aggregate:
    __slots__ = ()
    takes = 1

    def add(self, *values: Any) -> None:
        raise NotImplementedError

    def result(self) -> Any:
        raise NotImplementedError


class Count(Aggregate):
    __slots__ = ("count",)

    def __init__(self) -> None:
        self.count = 0

    def add(self, *values: Any) -> None:
        self.count += 1

    def result(self) -> int:
        return self.count


class Sum(Aggregate):
    __slots__ = ("total",)

    def __init__(self) -> None:
        self.total: Any = None  # the sum of no rows is NULL, not 0

    def add(self, *values: Any) -> None:
        self.total = values[0] if self.total is None else self.total + values[0]

    def result(self) -> Any:
        return self.total


class Average(Aggregate):
    __slots__ = ("count", "total")

    def __init__(self) -> None:
        self.count = 0
        self.total: Any = 0

    def add(self, *values: Any) -> None:
        self.count += 1
        self.total += values[0]

    def result(self) -> float | None:
        return self.total / self.count if self.count else None


class Minimum(Aggregate):
    __slots__ = ("best",)

    def __init__(self) -> None:
        self.best: Any = None

    def add(self, *values: Any) -> None:
        if self.best is None or values[0] < self.best:
            self.best = values[0]

    def result(self) -> Any:
        return self.best


class Maximum(Minimum):
    __slots__ = ()

    def add(self, *values: Any) -> None:
        if self.best is None or values[0] > self.best:
            self.best = values[0]


class AnyValue(Minimum):
    """The first value that is not NULL."""

    __slots__ = ()

    def add(self, *values: Any) -> None:
        if self.best is None:
            self.best = values[0]


class ArgMax(Aggregate):
    """arg_max(batter, runs) is the batter with the most runs. The first one wins a tie."""

    __slots__ = ("best", "holder")
    takes = 2

    def __init__(self) -> None:
        self.best: Any = None
        self.holder: Any = None

    def add(self, *values: Any) -> None:
        if self.best is None or values[1] > self.best:
            self.holder, self.best = values

    def result(self) -> Any:
        return self.holder


class ArgMin(ArgMax):
    __slots__ = ()

    def add(self, *values: Any) -> None:
        if self.best is None or values[1] < self.best:
            self.holder, self.best = values


class Variance(Aggregate):
    """Welford's method: one pass, and no large sums that lose digits."""

    __slots__ = ("count", "mean", "squares")

    def __init__(self) -> None:
        self.count = 0
        self.mean = 0.0
        self.squares = 0.0

    def add(self, *values: Any) -> None:
        self.count += 1
        away = values[0] - self.mean
        self.mean += away / self.count
        self.squares += away * (values[0] - self.mean)

    def result(self) -> float | None:
        return self.squares / (self.count - 1) if self.count > 1 else None


class Deviation(Variance):
    __slots__ = ()

    def result(self) -> float | None:
        variance = super().result()
        return None if variance is None else math.sqrt(variance)


class Median(Aggregate):
    __slots__ = ("values",)

    def __init__(self) -> None:
        self.values: list[float] = []

    def add(self, *values: Any) -> None:
        self.values.append(values[0])

    def result(self) -> float | None:
        if not self.values:
            return None
        self.values.sort()
        middle = len(self.values) // 2
        if len(self.values) % 2:
            return float(self.values[middle])
        return (self.values[middle - 1] + self.values[middle]) / 2


class StringAgg(Aggregate):
    __slots__ = ("parts",)
    takes = 2

    def __init__(self) -> None:
        self.parts: list[str] = []

    def add(self, *values: Any) -> None:
        if self.parts:
            self.parts.append(values[1])
        self.parts.append(values[0])

    def result(self) -> str | None:
        return "".join(self.parts) if self.parts else None


class BoolAnd(Aggregate):
    __slots__ = ("answer",)

    def __init__(self) -> None:
        self.answer: bool | None = None

    def add(self, *values: Any) -> None:
        self.answer = values[0] if self.answer is None else self.answer and values[0]

    def result(self) -> bool | None:
        return self.answer


class BoolOr(BoolAnd):
    __slots__ = ()

    def add(self, *values: Any) -> None:
        self.answer = values[0] if self.answer is None else self.answer or values[0]


# name: (class, what it takes, what it gives). SAME means the type of the first argument.
AGGREGATES: dict[str, tuple[type[Aggregate], str, str]] = {
    "count": (Count, "ANY", BIGINT),
    "sum": (Sum, "NUMBER", "SAME"),
    "avg": (Average, "NUMBER", DOUBLE),
    "min": (Minimum, "ANY", "SAME"),
    "max": (Maximum, "ANY", "SAME"),
    "any_value": (AnyValue, "ANY", "SAME"),
    "arg_max": (ArgMax, "ANY", "SAME"),
    "arg_min": (ArgMin, "ANY", "SAME"),
    "variance": (Variance, "NUMBER", DOUBLE),
    "stddev": (Deviation, "NUMBER", DOUBLE),
    "median": (Median, "NUMBER", DOUBLE),
    "string_agg": (StringAgg, VARCHAR, VARCHAR),
    "bool_and": (BoolAnd, BOOLEAN, BOOLEAN),
    "bool_or": (BoolOr, BOOLEAN, BOOLEAN),
}
