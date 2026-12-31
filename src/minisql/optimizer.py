"""Two changes that make a plan faster without changing its answer.

`push` moves each filter as close to the table as it can go, so joins and groups see fewer rows.
`prune` drops columns that nothing above needs, so they are never read from the file.
"""

from __future__ import annotations

from .expressions import Expr, column
from .plan import (
    Distinct,
    Filter,
    GroupBy,
    Join,
    Limit,
    Lookup,
    Node,
    Project,
    Scan,
    Shared,
    Sort,
    Window,
)

# --- filters go down ---


def push(node: Node, conditions: list[Expr]) -> Node:
    """Apply the conditions to the rows of `node`, as low down as possible."""
    if not conditions:
        return node
    if isinstance(node, Filter):
        return push(node.children[0], node.conditions + conditions)
    if isinstance(node, Sort | Distinct):
        node.children = (push(node.children[0], conditions),)
        return node
    if isinstance(node, Join):
        return push_into_join(node, conditions)
    below: list[Expr] = []
    here: list[Expr] = []
    if isinstance(node, Project):
        below = [with_values(c, node.values) for c in conditions]
    elif isinstance(node, GroupBy):
        # A condition on the keys keeps or drops whole groups, so it can run before grouping.
        for c in conditions:
            used = c.columns()
            if used and max(used) < len(node.keys):
                below.append(with_values(c, node.keys))
            else:
                here.append(c)
    elif isinstance(node, Window):
        # The same is true for the columns that every PARTITION BY has.
        shared = set.intersection(*(partition_columns(call) for call in node.calls))
        for c in conditions:
            (below if c.columns() and c.columns() <= shared else here).append(c)
    else:
        here = conditions
    if below:
        node.children = (push(node.children[0], below),)
    return filter_here(node, here)


def with_values(condition: Expr, values: list[Expr]) -> Expr:
    """Write the condition in terms of what the columns were made from."""
    return condition.transform(lambda e: values[e.data] if e.op == "column" else None)


def partition_columns(call: Expr) -> set[int]:
    spec = call.data
    keys = call.args[spec.args : spec.args + spec.partition]
    return {key.data for key in keys if key.op == "column"}


def filter_here(node: Node, conditions: list[Expr]) -> Node:
    """A filter, or a lookup when a subquery compares a column with a value from outside."""
    if not conditions:
        return node
    keys, wanted, rest = [], [], []
    if not node.uses_outer_query():
        for c in conditions:
            for inner, outer in (c.args, c.args[::-1]) if c.op == "=" else ():
                if (
                    inner.columns()
                    and not inner.has("param")
                    and outer.has("param")
                    and not outer.columns()
                ):
                    keys.append(inner)
                    wanted.append(outer)
                    break
            else:
                rest.append(c)
    if keys:
        node = Lookup(node, keys, wanted)
        conditions = rest
    return Filter(node, conditions) if conditions else node


def push_into_join(node: Join, conditions: list[Expr]) -> Node:
    left, right = node.children
    if node.kind in ("INNER", "CROSS"):
        joined = [Expr("=", "BOOLEAN", (a, shift(b, left.width))) for a, b in node.keys]
        return make_join("INNER", left, right, joined + node.rest + conditions)
    # An outer join adds rows with NULLs on one side, so only the other side can be filtered early.
    here = []
    for c in conditions:
        used = c.columns()
        if used and node.kind == "LEFT" and max(used) < left.width:
            left = push(left, [c])
        elif used and node.kind == "RIGHT" and min(used) >= left.width:
            right = push(right, [shift(c, -left.width)])
        else:
            here.append(c)
    node.children = (left, right)
    return filter_here(node, here)


def shift(expr: Expr, by: int) -> Expr:
    return expr.move({i: i + by for i in expr.columns()})


def make_join(kind: str, left: Node, right: Node, conditions: list[Expr]) -> Node:
    """Sort the conditions into filters for one side, pairs for the hash join, and the rest."""
    keys: list[tuple[Expr, Expr]] = []
    rest: list[Expr] = []
    width = left.width
    for c in conditions:
        used = c.columns()
        if used and max(used) < width and kind in ("INNER", "RIGHT"):
            left = push(left, [c])
        elif used and min(used) >= width and kind in ("INNER", "LEFT"):
            right = push(right, [shift(c, -width)])
        elif pair := hash_pair(c, width):
            keys.append(pair)
        else:
            rest.append(c)
    return Join(kind, left, right, keys, rest)


def hash_pair(condition: Expr, width: int) -> tuple[Expr, Expr] | None:
    """`left column = right column`, in either order. The right side is moved to its own rows."""
    if condition.op != "=":
        return None
    for a, b in (condition.args, condition.args[::-1]):
        on_left, on_right = a.columns(), b.columns()
        if on_left and on_right and max(on_left) < width and min(on_right) >= width:
            return a, shift(b, -width)
    return None


# --- columns that nobody needs go away ---


def prune(node: Node, needed: set[int]) -> tuple[Node, dict[int, int]]:
    """Drop columns outside `needed`. Also says where each kept column is now."""
    if isinstance(node, Scan):
        kept = sorted(needed)
        return Scan(node.table, [node.columns[i] for i in kept]), places(kept)
    if isinstance(node, Project):
        kept = sorted(needed)
        values = [node.values[i] for i in kept]
        child, moved = prune(node.children[0], used_by(values))
        return Project(child, [v.move(moved) for v in values]), places(kept)
    if isinstance(node, Filter):
        child, moved = prune(node.children[0], needed | used_by(node.conditions))
        return Filter(child, [c.move(moved) for c in node.conditions]), moved
    if isinstance(node, Lookup):
        child, moved = prune(node.children[0], needed | used_by(node.keys))
        return Lookup(child, [k.move(moved) for k in node.keys], node.wanted), moved
    if isinstance(node, Join):
        return prune_join(node, needed)
    if isinstance(node, GroupBy):
        count = len(node.keys)
        kept = [i for i in range(len(node.aggregates)) if i + count in needed]
        aggregates = [node.aggregates[i] for i in kept]
        child, moved = prune(node.children[0], used_by(node.keys + aggregates))
        keys = [k.move(moved) for k in node.keys]
        grouped = GroupBy(child, keys, [a.move(moved) for a in aggregates])
        return grouped, places([*range(count), *(i + count for i in kept)])
    if isinstance(node, Window):
        width = node.children[0].width
        kept = [i for i in range(len(node.calls)) if i + width in needed]
        calls = [node.calls[i] for i in kept]
        below = {i for i in needed if i < width} | used_by(calls)
        child, moved = prune(node.children[0], below)
        if not calls:
            return child, moved
        moved = moved | {i + width: child.width + at for at, i in enumerate(kept)}
        return Window(child, [c.move(moved) for c in calls]), moved
    if isinstance(node, Sort):
        child, moved = prune(node.children[0], needed | used_by([k for k, _, _ in node.keys]))
        return Sort(child, [(k.move(moved), down, first) for k, down, first in node.keys]), moved
    if isinstance(node, Limit):
        child, moved = prune(node.children[0], needed)
        return Limit(child, node.limit, node.offset), moved
    if not isinstance(node, Shared):  # DISTINCT and UNION compare whole rows
        node.children = tuple(prune(c, set(range(c.width)))[0] for c in node.children)
    return node, places(list(range(node.width)))


def prune_join(node: Join, needed: set[int]) -> tuple[Node, dict[int, int]]:
    left, right = node.children
    width = left.width
    both = needed | used_by(node.rest)
    left, left_moved = prune(
        left, {i for i in both if i < width} | used_by([a for a, _ in node.keys])
    )
    right, right_moved = prune(
        right, {i - width for i in both if i >= width} | used_by([b for _, b in node.keys])
    )
    moved = left_moved | {i + width: at + left.width for i, at in right_moved.items()}
    keys = [(a.move(left_moved), b.move(right_moved)) for a, b in node.keys]
    return Join(node.kind, left, right, keys, [r.move(moved) for r in node.rest]), moved


def used_by(expressions: list[Expr]) -> set[int]:
    return {i for e in expressions for i in e.columns()}


def places(kept: list[int]) -> dict[int, int]:
    return {old: new for new, old in enumerate(kept)}


def keep_columns(node: Node, count: int) -> Node:
    """Prune a finished plan so that its rows have exactly the first `count` columns."""
    pruned, moved = prune(node, set(range(count)))
    if pruned.width == count and all(moved[i] == i for i in range(count)):
        return pruned
    return Project(pruned, [column(moved[i], "NULL", "") for i in range(count)])
