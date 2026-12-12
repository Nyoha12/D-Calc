"""One continuous waist, expressed as linked axial coordinates and grid diameters."""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Mapping


_PATH = "geometry_constraints.waist_profile"
_TOTAL, _START, _WIDTH = "total_length_cm", "start_cm", "width_cm"
_INLET, _WAIST, _OUTLET = "inlet_diameter_cm", "diameter_cm", "body_exit_diameter_cm"
_BELL, _EXIT = "bell_start_cm", "bell_exit_diameter_cm"


def _keys(data, required, optional=()):
    if not isinstance(data, Mapping):
        raise ValueError(f"{_PATH}: mapping required")
    for key in required:
        if key not in data:
            raise ValueError(f"{_PATH}: missing {key}")
    for key in data:
        if key not in required and key not in optional:
            raise ValueError(f"{_PATH}: unexpected field {key!r}")


def _number(value, key):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{_PATH}.{key}: finite number required")
    return float(value)


def _range(data, key):
    raw = data[key]
    pair = raw if isinstance(raw, (tuple, list)) else (raw, raw)
    if len(pair) != 2:
        raise ValueError(f"{_PATH}.{key}: expected a number or [min, max]")
    lo, hi = (Decimal(str(_number(x, key))) for x in pair)
    if lo > hi or lo < 0 or (not lo and key != _WIDTH):
        raise ValueError(f"{_PATH}.{key}: invalid minimum/maximum")
    return lo, hi


def _intersection(name, *ranges):
    lo, hi = max(r[0] for r in ranges), min(r[1] for r in ranges)
    if lo > hi:
        raise ValueError(f"{_PATH}.{name}: no feasible interval")
    return lo, hi


def _decimal(pair):
    return tuple(Decimal(str(x)) for x in pair)


def _plus(a, b):
    return a[0] + b[0], a[1] + b[1]


def _minus(a, b):
    return a[0] - b[1], a[1] - b[0]


class WaistProfile:
    """A zero-width waist joins two cones. A positive width inserts a cylinder."""

    def __init__(self, raw, bounds):
        _keys(raw, (_TOTAL, _START, _WIDTH, _INLET, _WAIST, _OUTLET), ("bell",))
        if not bounds.reverse:
            raise ValueError(f"{_PATH}: requires allow_reverse_taper")
        self.bounds = bounds
        self.step = Decimal(str(bounds.step))
        self.length = _decimal(bounds.length)
        width = _range(raw, _WIDTH)
        if width[0] == 0 < width[1]:
            raise ValueError(f"{_PATH}.width_cm: choose zero or a strictly positive interval")
        self.layout = (3 if width[1] else 2, "bell" in raw)
        if self.layout not in bounds.layouts:
            raise ValueError(f"{_PATH}: incompatible body_segments count, lengths or bell permission")

        axes = {
            _TOTAL: _intersection(_TOTAL, _range(raw, _TOTAL), _decimal(bounds.total)),
            _START: _intersection(_START, _range(raw, _START), self.length),
            _WIDTH: _intersection(_WIDTH, width, self.length) if width[1] else width,
        }
        ticks = {k: self._grid(raw, k, bounds.grid) for k in (_INLET, _WAIST, _OUTLET)}
        self.kind = self.parameter = None
        if self.layout[1]:
            bell = raw["bell"]
            if not isinstance(bell, Mapping) or f"flare_{bell.get('kind')}" not in bounds.bells:
                raise ValueError(f"{_PATH}.bell.kind: expected an allowed bell type")
            self.kind = "flare_" + bell["kind"]
            self.parameter = {"powerlaw": "power", "exponential": "flare_parameter"}.get(bell["kind"])
            params = [self.parameter] if self.parameter else []
            _keys(bell, ("kind", _START, "exit_diameter_cm", *params))
            if self.parameter:
                minimum = .05 if self.parameter == "power" else 1e-6
                self.flare = _intersection(self.parameter, _range(bell, self.parameter),
                                           _decimal((max(minimum, bounds.flare[0]), bounds.flare[1])))
            axes[_BELL] = _range(bell, _START)
            # Zero normally means "no bell". Here the bell is mandatory, so
            # require a distinct axial coordinate even on a boundary draw.
            lo, hi = bounds.bell_length
            min_bell = max(lo, math.ulp(float(axes[_TOTAL][1])))
            self.tail = _intersection("bell.length_cm", _decimal((min_bell, hi)))
            ticks[_OUTLET] = _intersection(_OUTLET, ticks[_OUTLET], bounds.throat)
            ticks[_EXIT] = self._grid(bell, "exit_diameter_cm", bounds.exit)

        self.axes = self._axial(axes)
        self.ticks = self._diameters(ticks)
        self.ranges = {k: tuple(map(float, v)) for k, v in self.axes.items()}
        self.ranges.update({k: tuple(map(bounds.diameter_at, v)) for k, v in self.ticks.items()})
        if self.parameter:
            self.ranges[self.parameter] = tuple(map(float, self.flare))
        if all(lo == hi for lo, hi in self.axes.values()):
            # Reject a fully constrained total that cannot be represented by the native segments.
            self.segments({key: pair[0] for key, pair in self.ranges.items()})

    def _grid(self, data, key, limits):
        pair = tuple(d / self.step for d in _range(data, key))
        if any(t != int(t) for t in pair):
            raise ValueError(f"{_PATH}.{key}: both endpoints must lie on the diameter grid")
        return _intersection(key, tuple(map(int, pair)), limits)

    def _axial(self, ranges):
        """Project the sum of start, width and outlet cone onto each coordinate."""
        start, width, total = ranges[_START], ranges[_WIDTH], ranges[_TOTAL]
        end = _plus(_plus(start, width), self.length)
        if self.kind:
            end = _intersection(_BELL, end, ranges[_BELL], _minus(total, self.tail))
            total = _intersection(_TOTAL, total, _plus(end, self.tail))
        else:
            total = end = _intersection(_TOTAL, total, end)
        after_waist = _minus(end, self.length)
        projected = {_TOTAL: total,
                     _START: _intersection(_START, start, _minus(after_waist, width)),
                     _WIDTH: _intersection(_WIDTH, width, _minus(after_waist, start))}
        if self.kind:
            projected[_BELL] = end
        return projected

    def _diameters(self, ranges):
        """Both cones must be strict. The optional bell must also expand."""
        inlet, waist, body = ranges[_INLET], ranges[_WAIST], ranges[_OUTLET]
        if self.kind:
            body = body[0], min(body[1], ranges[_EXIT][1] - 1)
        projected = {
            _WAIST: (waist[0], min(waist[1], inlet[1] - 1, body[1] - 1)),
            _INLET: (max(inlet[0], waist[0] + 1), inlet[1]),
            _OUTLET: (max(body[0], waist[0] + 1), body[1]),
        }
        if self.kind:
            lo, hi = ranges[_EXIT]
            projected[_EXIT] = max(lo, projected[_OUTLET][0] + 1), hi
        return {k: _intersection(k, pair) for k, pair in projected.items()}

    def draw(self, rng, *, edges=False, preferred=None):
        """Resolve preferred coordinates first, then sample the remaining feasible domain."""
        preferred = {} if preferred is None else preferred
        _keys(preferred, (), self.ranges)
        values = {}

        def draw_group(ranges, project, grid=False):
            limits = dict(ranges)
            for key in sorted(limits, key=lambda k: k not in preferred):
                lo, hi = limits[key]
                if key in preferred:
                    x = Decimal(str(_number(preferred[key], key)))
                    x = round(x / self.step) if grid else x
                elif edges:
                    x = rng.choice((lo, hi))
                elif grid:
                    x = rng.randint(lo, hi)
                else:
                    x = Decimal(str(rng.uniform(float(lo), float(hi))))
                x = min(max(x, lo), hi)
                values[key] = self.bounds.diameter_at(x) if grid else float(x)
                limits[key] = x, x
                limits = project(limits)

        draw_group(self.axes, self._axial)
        draw_group(self.ticks, self._diameters, grid=True)
        if self.parameter:
            draw_group({self.parameter: self.flare}, lambda x: x)
        return values

    def _lengths(self, values):
        """Close the final cone and bell at their target positions in binary floats."""
        target = values[_TOTAL]
        lengths = [values[_START]]
        limits = [self.ranges[_START]]
        if self.layout[0] == 3:
            lengths.append(values[_WIDTH])
            limits.append(self.ranges[_WIDTH])

        def close_at(end, pair):
            length = math.fsum([end] + [-x for x in lengths])
            # Subtraction at an exact boundary can lose a few low bits.
            if not pair[0] - 2 * math.ulp(end) <= length <= pair[1] + 2 * math.ulp(end):
                raise ValueError(f"{_PATH}: infeasible segment length")
            lengths.append(min(max(length, pair[0]), pair[1]))
            limits.append(pair)

        close_at(values.get(_BELL, target), self.bounds.length)
        if self.kind:
            close_at(target, tuple(map(float, self.tail)))
        # Match Design.total_length_cm's summation at a locked total. A single
        # rounding on a free joint avoids moving locked starts or widths.
        if sum(lengths) == target:
            return lengths
        # A tie between adjacent floats may skip the target. In that case
        # move one free length before closing another joint.
        direction = math.inf if sum(lengths) < target else -math.inf

        def neighbors():
            yield lengths
            for i, (value, (lo, hi)) in enumerate(zip(lengths, limits)):
                # A sequential float sum can absorb a whole step of a
                # shorter section. Also try the step of its rounded prefix.
                prefix = sum(lengths[:i + 1])
                shifted = math.nextafter(prefix, direction) - prefix
                for new in (math.nextafter(value, direction),
                            math.nextafter(value + shifted, direction)):
                    if lo <= new <= hi:
                        yield lengths[:i] + [new] + lengths[i + 1:]

        for candidate in neighbors():
            for i in reversed(range(len(lengths))):
                lo, hi = limits[i]
                trial = candidate.copy()
                residual = math.fsum([target] + [-x for j, x in enumerate(candidate) if i != j])
                # Older Python versions sum in order, rounding intermediate
                # positions. Also try closing against that rounded prefix.
                choices = [residual]
                if i == len(lengths) - 1:
                    choices.append(target - sum(candidate[:i]))
                for value in choices:
                    trial[i] = min(max(value, lo), hi)
                    if sum(trial) == target:
                        return trial
        return lengths

    def segments(self, values):
        """Build the native segment descriptions, leaving material assignment to search."""
        _keys(values, self.ranges)
        for key, (lo, hi) in self.ranges.items():
            if not lo <= _number(values[key], key) <= hi:
                raise ValueError(f"{_PATH}.{key}: outside permitted interval")
        lengths = self._lengths(values)
        waist, body = values[_WAIST], values[_OUTLET]

        def part(kind, index, inlet, outlet, **params):
            return dict(kind=kind, length_cm=lengths[index], d_in_cm=inlet,
                        d_out_cm=outlet, profile_params=params)

        bodies = [part("cone", 0, values[_INLET], waist)]
        if self.layout[0] == 3:
            bodies.append(part("cylinder", 1, waist, waist))
        bodies.append(part("cone", len(bodies), waist, body))
        bell = None
        if self.kind:
            params = {self.parameter: values[self.parameter]} if self.parameter else {}
            bell = part(self.kind, -1, body, values[_EXIT], **params)
        self.read(bodies, bell)
        return bodies, bell

    def read(self, bodies, bell):
        """Validate actual native segments, with no projection or mutation."""
        if not isinstance(bodies, (tuple, list)) or (len(bodies), bell is not None) != self.layout:
            raise ValueError(f"{_PATH}: unexpected segment count or bell presence")
        segments = list(bodies) + ([bell] if self.kind else [])
        kinds = ["cone"] + (["cylinder"] if len(bodies) == 3 else []) + ["cone"]
        if self.kind:
            kinds.append(self.kind)
        lengths = []
        previous = None
        for segment, kind in zip(segments, kinds):
            if not isinstance(segment, Mapping) or segment.get("kind") != kind:
                raise ValueError(f"{_PATH}: expected {kind} segment")
            parameter = self.parameter if segment is bell else None
            _keys(segment.get("profile_params", {}), (parameter,) if parameter else ())
            length = _number(segment.get("length_cm"), "length_cm")
            lo, hi = self.bounds.bell_length if segment is bell else self.bounds.length
            if not lo <= length <= hi or length <= 0:
                raise ValueError(f"{_PATH}: invalid segment length")
            lengths.append(length)
            inlet = _number(segment.get("d_in_cm"), "d_in_cm")
            outlet = _number(segment.get("d_out_cm"), "d_out_cm")
            if previous is not None and inlet != previous:
                raise ValueError(f"{_PATH}: discontinuous joint")
            if kind == "cylinder" and inlet != outlet:
                raise ValueError(f"{_PATH}: waist must be cylindrical")
            previous = outlet

        total = sum(lengths)
        if not self.bounds.total[0] <= total <= self.bounds.total[1]:
            raise ValueError(f"{_PATH}: total length outside global limits")
        waist, body = bodies[0]["d_out_cm"], bodies[-1]["d_out_cm"]
        if not waist < min(bodies[0]["d_in_cm"], body) or (self.kind and not body < bell["d_out_cm"]):
            raise ValueError(f"{_PATH}: require strict constriction and subsequent expansion")
        result = {_START: lengths[0], _WIDTH: lengths[1] if len(bodies) == 3 else 0.,
                  _TOTAL: total, _INLET: bodies[0]["d_in_cm"], _WAIST: waist, _OUTLET: body}
        if self.kind:
            result.update({_BELL: sum(lengths[:-1]), _EXIT: bell["d_out_cm"]})
            if self.parameter:
                result[self.parameter] = _number(bell["profile_params"][self.parameter], self.parameter)
        for key, (lo, hi) in self.ranges.items():
            value = result[key]
            # Only derived positions accumulate rounding error.
            error = 2 * math.ulp(value) if key in (_TOTAL, _BELL) else 0.
            if not lo - error <= value <= hi + error:
                raise ValueError(f"{_PATH}.{key}: outside permitted interval")
            if key in self.ticks and value != self.bounds.diameter_at(round(Decimal(str(value)) / self.step)):
                raise ValueError(f"{_PATH}.{key}: off the diameter grid")
        return result
