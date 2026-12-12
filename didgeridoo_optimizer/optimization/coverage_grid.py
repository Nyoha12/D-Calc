"""Sample closed diameter grids without allocating the Cartesian product."""
from __future__ import annotations

import math
from random import Random
from typing import Iterator

from .objectives import admissible
from .profile_bounds import ProfileBounds


def _permutation(size: int, rng: Random, first: int | None = None) -> Iterator[int]:
    """Fisher-Yates with only the visited swaps. Size may exceed sys.maxsize."""
    swaps = {}
    while size:
        index = rng.randrange(size) if first is None else first
        first = None
        size -= 1
        value = swaps.pop(index, index)
        if index != size:
            swaps[index] = swaps.pop(size, size)
        yield value


def _digits(rank: int, radix: int, width: int) -> Iterator[int]:
    for _ in range(width):
        rank, digit = divmod(rank, radix)
        yield digit


def _complement(rank: int, radix: int, ordinary: int, width: int) -> Iterator[int]:
    """Unrank words containing at least one digit >= ordinary, without retries.

    Of radix**width - ordinary**width words, put those starting with such
    a digit first. Otherwise choose one of the ordinary leading digits
    and apply the same rule to the suffix, iteratively for long bodies.
    """
    suffixes = radix ** (width - 1)
    for remaining in reversed(range(width)):
        block = (radix - ordinary) * suffixes
        if rank < block:
            digit, tail = divmod(rank, suffixes)
            yield ordinary + digit
            yield from _digits(tail, radix, remaining)
            return
        rank, digit = divmod(rank - block, ordinary)
        yield digit
        suffixes //= radix


def _central_rank(radix: int, width: int, rng: Random) -> int:
    """Rank of a straight middle bore among the strictly interior shapes."""
    if radix == 1:
        return 0
    digit = radix // 2 if radix % 2 else rng.choice((radix // 2 - 1, radix // 2))
    return digit * ((radix ** width - 1) // (radix - 1))


def _mixed_digits(rank: int, n: int, width: int) -> Iterator[int]:
    """Visit both an endpoint (0 or 1) and an interior tick (2 through n-1).

    Partition by the first joint. Its suffix must include at least one
    joint from the opposite group. Swap the digit labels for the second
    partition so the same complement decoder covers both.
    """
    starts_at_end = 2 * (n ** (width - 1) - 2 ** (width - 1))
    if rank < starts_at_end:
        tail, first = divmod(rank, 2)
        yield first
        yield from _complement(tail, n, 2, width - 1)
    else:
        tail, first = divmod(rank - starts_at_end, n - 2)
        yield first + 2
        for d in _complement(tail, n, n - 2, width - 1):
            yield (d + 2) % n


class GridRefinement:
    """Try local moves only after observing differences in admissible scores."""

    def __init__(self, bounds: ProfileBounds, rng: Random):
        self.bounds = bounds
        self.rng = rng
        self.best = -math.inf
        self.low = math.inf
        self.moves = iter(())
        self.visited = set()

    def observe(self, rows, config):
        winner = None
        for row in rows:
            score = row["aggregate_score"]
            if not math.isfinite(score) or not admissible(row, config):
                continue
            self.low = min(self.low, score)
            if score > self.best:
                self.best = score
                winner = row["genome"]["body_segments"]
        if winner:
            diameters = [winner[0]["d_in_cm"], *(s["d_out_cm"] for s in winner)]
            self.moves = self._moves([round(d / self.bounds.step) for d in diameters])

    def _moves(self, joints):
        # A strict improvement restarts the sweep. Otherwise narrow the
        # radius to one tick, then give all slots back to exploration.
        lo, hi = self.bounds.grid
        axes = list(range(len(joints)))
        self.rng.shuffle(axes)
        radius = max(1, (hi - lo) // 4)
        while radius:
            for i in axes:
                sign = self.rng.choice((-1, 1))
                for delta in (sign * radius, -sign * radius):
                    tick = joints[i] + delta
                    if lo <= tick <= hi:
                        yield (*joints[:i], tick, *joints[i+1:])
            radius //= 2

    def suggest(self):
        if self.low < self.best:
            for joints in self.moves:
                if joints not in self.visited and any(t not in self.bounds.grid for t in joints):
                    return joints
        return None


def indexed_codes(
    bounds: ProfileBounds, rng: Random, guide: GridRefinement | None = None,
) -> Iterator[tuple[list[int | None], str]]:
    """One canonical construction per bore, then the remaining constructions.

    The first code value is the inlet tick. Subsequent values are cone
    outlet ticks or None for a cylinder. All choices use the supplied RNG.
    """
    count, _ = bounds.layouts[0]
    lo, hi = bounds.grid
    n = hi - lo + 1
    width = count + 1
    bores = n ** width
    corners = min(2, n) ** width
    interior = max(n - 2, 0) ** width
    mixed = bores - corners - interior
    corner_order = _permutation(corners, rng)
    first = _central_rank(n - 2, width, rng) if interior else None
    inner_order = _permutation(interior, rng, first)
    mixed_order = _permutation(mixed, rng)

    def unvisited(order):
        for digits in order:
            # Digits 0 and 1 address the two endpoints, the rest the interior.
            joints = tuple(lo if d == 0 else hi if d == 1 else lo + d - 1 for d in digits)
            if guide is None or joints not in guide.visited:
                yield joints

    end_points = unvisited(_digits(i, min(2, n), width) for i in corner_order)
    inner_points = unvisited((d + 2 for d in _digits(i, n - 2, width)) for i in inner_order)
    mixed_points = unvisited(_mixed_digits(i, n, width) for i in mixed_order)

    # Protect the interior as well as the corners as dimension grows.
    # Each cycle tries interior, mixed, local (or a random non-corner),
    # then a corner. Redistribute empty slots. A local move consumes one
    # shape from its own class and will be skipped in that permutation.
    for index in range(bores):
        slot = index % 4
        local = guide.suggest() if guide and slot == 2 and (mixed or interior) else None
        if local is not None:
            joints = local
            origin = "coverage_grid_local"
            if any(t in bounds.grid for t in joints):
                mixed -= 1
            else:
                interior -= 1
        elif corners and (not (mixed or interior) or slot == 3):
            joints = next(end_points)
            origin = "coverage_grid_corner"
            corners -= 1
        elif interior and (not mixed or slot == 0 or
                           (slot != 1 and rng.randrange(interior + mixed) < interior)):
            joints = next(inner_points)
            origin = "coverage_grid_interior"
            interior -= 1
        else:
            joints = next(mixed_points)
            origin = "coverage_grid_mixed"
            mixed -= 1
        if guide:
            guide.visited.add(joints)
        code = [joints[0]]
        code.extend(None if a == b else b for a, b in zip(joints, joints[1:]))
        yield code, origin

    # In each section digits 0..n-1 encode the canonical outlet (cylinder
    # on equality). Digit n is an equal-ended cone. Require at least one
    # such digit to avoid any overlap with the first pass.
    for rank in _permutation(n * ((n + 1) ** count - n ** count), rng):
        rank, start = divmod(rank, n)
        inlet = lo + start
        code = [inlet]
        for digit in _complement(rank, n + 1, n, count):
            if digit == n:
                code.append(inlet)
            else:
                outlet = lo + digit
                code.append(None if outlet == inlet else outlet)
                inlet = outlet
        yield code, "coverage_grid_variant"
