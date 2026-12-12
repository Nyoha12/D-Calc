"""Sample closed diameter grids without allocating the Cartesian product."""
from __future__ import annotations

from random import Random
from typing import Iterator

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


def _central_rank(n: int, width: int, rng: Random) -> int:
    """Rank of a straight middle bore in the non-corner permutation."""
    middle = n // 2 if n % 2 else rng.choice((n // 2 - 1, n // 2))
    digit = middle + 1  # The first two digits are reserved for endpoints.
    # This word starts with a non-endpoint, then repeats the same digit.
    suffixes = n ** (width - 1)
    return (digit - 2) * suffixes + digit * ((suffixes - 1) // (n - 1))


def indexed_codes(bounds: ProfileBounds, rng: Random) -> Iterator[tuple[list[int | None], str]]:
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
    others = bores - corners
    corner_order = _permutation(corners, rng)
    # Include a central reference even when most bores touch a bound.
    first = _central_rank(n, width, rng) if others else None
    other_order = _permutation(others, rng, first)

    # Reserve one in four calls for corners while both sets are available.
    # This is a sampling heuristic, not a weighting of the objectives.
    for index in range(bores):
        if corners and (not others or index % 4 == 3):
            digits = _digits(next(corner_order), min(2, n), width)
            origin = "coverage_grid_corner"
            corners -= 1
        else:
            digits = _complement(next(other_order), n, 2, width)
            origin = "coverage_grid_other"
            others -= 1
        # Digits 0 and 1 address the two endpoints, the rest the interior.
        joints = [lo if d == 0 else hi if d == 1 else lo + d - 1 for d in digits]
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
