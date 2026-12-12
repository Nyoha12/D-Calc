"""Continuous physical sections joined at ordered, grid-aligned landmarks."""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Mapping


_PATH = "geometry_constraints.landmark_profile"
_INLET = "inlet_diameter_cm"
_BODY = {"narrow": "cone", "expand": "cone", "straight": "cylinder"}
_BELLS = {"conical": None, "exponential": "flare_parameter", "powerlaw": "power"}


def _keys(data, path, required, optional=()):
    label = f"{_PATH}.{path}" if path else _PATH
    if not isinstance(data, Mapping):
        raise ValueError(f"{label}: mapping required")
    for key in required:
        if key not in data:
            raise ValueError(f"{label}: missing {key}")
    for key in data:
        if key not in required and key not in optional:
            raise ValueError(f"{label}: unexpected field {key!r}")


def _number(value, path):
    try:
        if type(value) in (float, int) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{_PATH}.{path}: finite number required")


def _meet(a, b, name):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    if lo > hi:
        raise ValueError(f"{_PATH}.{name}: no feasible interval")
    return lo, hi


def _ticks(limits, step):
    lo, hi = (Decimal(str(v)) / step for v in limits)
    return max(1, math.ceil(lo)), math.floor(hi)


def _requested(raw, name, limits, step=None):
    pair = raw if isinstance(raw, (tuple, list)) else (raw, raw)
    if len(pair) != 2:
        raise ValueError(f"{_PATH}.{name}: number or [min, max] required")
    lo, hi = (_number(x, name) for x in pair)
    if not 0 < lo <= hi:
        raise ValueError(f"{_PATH}.{name}: positive ordered bounds required")
    if step is not None:
        a, b = Decimal(str(lo)) / step, Decimal(str(hi)) / step
        if a != int(a) or b != int(b):
            raise ValueError(f"{_PATH}.{name}: both endpoints must lie on the grid")
        lo, hi = int(a), int(b)
    return _meet((lo, hi), limits, name)


def _project(nodes, gaps, name):
    """Integer chain with gaps[i] bounding nodes[i+1] - nodes[i].

    Prefix reachability and suffix viability are intervals without holes.
    Their intersection gives exact marginal limits, in two linear passes.
    """
    nodes, gaps = list(nodes), list(gaps)
    for i, (low, high) in enumerate(gaps):
        lo, hi = nodes[i]
        nodes[i+1] = _meet(nodes[i+1], (lo + low, hi + high), f"sections.{i}.{name}")
    for i in reversed(range(len(gaps))):
        low, high = gaps[i]
        lo, hi = nodes[i+1]
        nodes[i] = _meet(nodes[i], (lo - high, hi - low), f"sections.{i}.{name}")
        gaps[i] = _meet(gaps[i], (lo - nodes[i][1], hi - nodes[i][0]), name)
    return nodes, gaps


def _pin(chain, index, value, *, gap=False):
    """Project a feasible mutation before fitting the inherited coordinates."""
    nodes, gaps = list(chain[0]), list(chain[1])
    intervals = gaps if gap else nodes
    intervals[index] = _meet(intervals[index], (value, value), "mutation")
    return _project(nodes, gaps, "mutation")


def _draw_chain(rng, edges, chain, targets, differences):
    """Keep compatible preferences even when only a late coordinate was given."""
    nodes, gaps = chain

    def restrict(values, wishes):
        return [pair if v is None else (v, v) for pair, v in zip(values, wishes)]

    if any(v is not None for v in targets + differences):
        try:
            nodes, gaps = _project(restrict(nodes, targets), restrict(gaps, differences), "preferred")
        except ValueError:
            # Incompatible inherited traits: keep upstream preferences first.
            pass

    result = []
    for i, (lo, hi) in enumerate(nodes):
        target = targets[i]
        if i:
            low, high = gaps[i-1]
            lo, hi = max(lo, result[-1] + low), min(hi, result[-1] + high)
            if target is None and differences[i-1] is not None:
                target = result[-1] + differences[i-1]
        if target is None:
            target = rng.choice((lo, hi)) if edges else rng.randint(lo, hi)
        result.append(min(max(target, lo), hi))
    return result


class LandmarkProfile:
    """One cone or cylinder per body section and an optional terminal bell."""

    def __init__(self, raw, bounds):
        _keys(raw, "", (_INLET, "sections"), ("axial_step_cm",))
        self.bounds = bounds
        self.axial_step_cm = _number(raw.get("axial_step_cm", .1), "axial_step_cm")
        if self.axial_step_cm <= 0 or bounds.total[1] / self.axial_step_cm > 2**52:
            raise ValueError(f"{_PATH}.axial_step_cm: positive representable step required")
        self.axis = Decimal(str(self.axial_step_cm))
        self.bore = Decimal(str(bounds.step))
        sections = raw["sections"]
        if not isinstance(sections, list) or not sections or len(sections) > 2049:
            raise ValueError(f"{_PATH}.sections: nonempty list of up to 2048 body sections and one bell required")
        total = _ticks(bounds.total, self.axis)
        x, dx = [(0, 0)], []
        y, dy = [_requested(raw[_INLET], _INLET, bounds.grid, self.bore)], []
        kinds = []
        self.parameter = None
        self.ranges = {}
        for i, section in enumerate(sections):
            key = f"sections.{i}"
            kind = section.get("kind") if isinstance(section, Mapping) else None
            if not isinstance(kind, str) or (kind not in _BODY and kind not in _BELLS):
                raise ValueError(f"{_PATH}.{key}.kind: unsupported section")
            kinds.append(kind)
            last, bell = i == len(sections) - 1, kind in _BELLS
            if bell and (not last or not i or "flare_" + kind not in bounds.bells):
                raise ValueError(f"{_PATH}.{key}: expected one allowed terminal bell after the body")
            if kind == "narrow" and not bounds.reverse:
                raise ValueError(f"{_PATH}.{key}: narrow requires allow_reverse_taper")
            required = ["kind"]
            if kind != "straight":
                required.append("diameter_cm")
            if _BELLS.get(kind):
                self.parameter = _BELLS[kind]
                required.append(self.parameter)
            _keys(section, key, required, ("end_cm", "length_cm"))
            if not ("length_cm" in section or "end_cm" in section):
                raise ValueError(f"{_PATH}.{key}: end_cm or length_cm required")

            end = total if last else (1, total[1])
            length = _ticks(bounds.bell_length if bell else bounds.length, self.axis)
            if "end_cm" in section:
                end = _requested(section["end_cm"], key + ".end_cm", end, self.axis)
            if "length_cm" in section:
                length = _requested(section["length_cm"], key + ".length_cm", length, self.axis)
            x.append(end)
            dx.append(length)

            if bell:
                y[-1] = _meet(y[-1], bounds.throat, key + ".throat")
            if kind == "straight":
                y.append(bounds.grid)
                dy.append((0, 0))
            else:
                limits = bounds.exit if bell else bounds.grid
                y.append(_requested(section["diameter_cm"], key + ".diameter_cm", limits, self.bore))
                dy.append((-bounds.grid[1], -1) if kind == "narrow" else (1, bounds.grid[1]))
            if bell and self.parameter:
                minimum = .05 if self.parameter == "power" else 1e-6
                self.flare_key = key + "." + self.parameter
                self.ranges[self.flare_key] = _requested(
                    section[self.parameter], self.flare_key, (max(minimum, bounds.flare[0]), bounds.flare[1]))

        self.kinds = tuple(kinds)
        has_bell = kinds[-1] in _BELLS
        self.layout = (len(kinds) - int(has_bell), has_bell)
        if self.layout not in bounds.layouts:
            raise ValueError(f"{_PATH}: incompatible body count or length bounds")
        self.axial = _project(x, dx, "end_cm")
        self.diameters = _project(y, dy, "diameter_cm")
        # Only user-specified coordinates participate in variation. Derived
        # positions, lengths and straight outlets are always reconstructed.
        self.ranges[_INLET] = self._cm(self.diameters[0][0], self.bore)
        for i, section in enumerate(sections):
            for field, interval, step in (("end_cm", self.axial[0][i+1], self.axis),
                                          ("length_cm", self.axial[1][i], self.axis),
                                          ("diameter_cm", self.diameters[0][i+1], self.bore)):
                if field in section:
                    self.ranges[f"sections.{i}.{field}"] = self._cm(interval, step)
        if all(lo == hi for lo, hi in self.axial[1]):
            self._lengths([lo for lo, _ in self.axial[1]])

    @staticmethod
    def _cm(interval, step):
        return tuple(float(v * step) for v in interval)

    def _pack(self, x, y, flare):
        values = {_INLET: self.bounds.diameter_at(y[0])}
        for i in range(len(self.kinds)):
            key = f"sections.{i}."
            if key + "end_cm" in self.ranges:
                values[key + "end_cm"] = float(x[i+1] * self.axis)
            if key + "length_cm" in self.ranges:
                values[key + "length_cm"] = float((x[i+1] - x[i]) * self.axis)
            if key + "diameter_cm" in self.ranges:
                values[key + "diameter_cm"] = self.bounds.diameter_at(y[i+1])
        if self.parameter:
            values[self.flare_key] = flare
        return values

    def draw(self, rng, *, edges=False, preferred=None, priority=None):
        preferred = {} if preferred is None else preferred
        _keys(preferred, "preferred", (), self.ranges)

        def wish(name, step):
            if name in preferred:
                lo, hi = self.ranges[name]
                value = min(max(_number(preferred[name], name), lo), hi)
                return round(Decimal(str(value)) / step)
            return None

        end, length, diameter = [None], [], [wish(_INLET, self.bore)]
        for i in range(len(self.kinds)):
            key = f"sections.{i}."
            end.append(wish(key + "end_cm", self.axis))
            length.append(wish(key + "length_cm", self.axis))
            diameter.append(wish(key + "diameter_cm", self.bore))
        axial, diameters = self.axial, self.diameters
        if priority is not None:
            if priority not in preferred:
                raise ValueError("A priority coordinate requires a preferred value")
            if priority == _INLET:
                diameters = _pin(diameters, 0, diameter[0])
            else:
                _, index, field = priority.split(".")
                i = int(index)
                if field == "length_cm":
                    axial = _pin(axial, i, length[i], gap=True)
                elif field == "end_cm":
                    axial = _pin(axial, i+1, end[i+1])
                elif field == "diameter_cm":
                    diameters = _pin(diameters, i+1, diameter[i+1])
                # The independent bell parameter is applied directly below.
        x = _draw_chain(rng, edges, axial, end, length)
        y = _draw_chain(rng, edges, diameters, diameter, [None] * len(length))
        flare = None
        if self.parameter:
            lo, hi = self.ranges[self.flare_key]
            if self.flare_key in preferred:
                flare = _number(preferred[self.flare_key], self.flare_key)
            else:
                flare = rng.choice((lo, hi)) if edges else rng.uniform(lo, hi)
            flare = min(max(flare, lo), hi)
        return self._pack(x, y, flare)

    def _lengths(self, ticks):
        """Render the integer chain using the native float sum at a strict global bound."""
        lengths = [float(t * self.axis) for t in ticks]
        total = sum(lengths)
        if self.bounds.total[0] <= total <= self.bounds.total[1]:
            return lengths
        target = float(sum(ticks) * self.axis)

        # Absorb only representation error, keeping every grid coordinate.
        # Prefer an end-based section over an explicitly fixed length.
        def locked(i):
            interval = self.ranges.get(f"sections.{i}.length_cm")
            return interval is not None and interval[0] == interval[1]

        # Python's sum implementation may use either sequential or
        # compensated addition. Try the discrepancies of both conventions.
        shift = target - total
        exact_shift = math.fsum([-target, *lengths])
        limits = [self.bounds.length] * self.layout[0]
        if self.layout[1]:
            limits.append(self.bounds.bell_length)

        def represents(i, value):
            lo, hi = limits[i]
            return lo <= value <= hi and round(Decimal(str(value)) / self.axis) == ticks[i]

        for i in sorted(reversed(range(len(ticks))), key=locked):
            prefix_correction = (sum(lengths[:i+1]) + shift) - sum(lengths[:i])
            for value in (lengths[i] + shift, lengths[i] - exact_shift, prefix_correction,
                          math.nextafter(prefix_correction, -math.inf), math.nextafter(prefix_correction, math.inf)):
                if represents(i, value):
                    trial = lengths.copy()
                    trial[i] = value
                    if sum(trial) == target:
                        return trial
                    # A tie in a sequential sum can skip the target. Closing
                    # the last joint after moving a prefix avoids that tie.
                    if i < len(ticks) - 1:
                        trial[-1] = target - sum(trial[:-1])
                        if represents(-1, trial[-1]) and sum(trial) == target:
                            return trial
        raise ValueError(f"{_PATH}: native lengths cannot represent this total")

    def segments(self, values):
        _keys(values, "values", self.ranges)
        for key, (lo, hi) in self.ranges.items():
            if not lo <= _number(values[key], key) <= hi:
                raise ValueError(f"{_PATH}.{key}: outside permitted interval")
        previous = values[_INLET]
        position = 0
        lengths, parts = [], []
        for i, kind in enumerate(self.kinds):
            key = f"sections.{i}."
            if key + "end_cm" in values:
                end = round(Decimal(str(values[key + "end_cm"])) / self.axis)
            else:
                end = position + round(Decimal(str(values[key + "length_cm"])) / self.axis)
            lengths.append(end - position)
            position = end
            outlet = values.get(key + "diameter_cm", previous)
            params = {}
            if kind in _BELLS and self.parameter:
                params[self.parameter] = values[self.flare_key]
            parts.append(dict(kind=_BODY.get(kind, "flare_" + kind), d_in_cm=previous, d_out_cm=outlet,
                              profile_params=params))
            previous = outlet
        for part, length in zip(parts, self._lengths(lengths)):
            part["length_cm"] = length
        bell = parts.pop() if self.layout[1] else None
        if self.read(parts, bell) != values:
            raise ValueError(f"{_PATH}: inconsistent coordinates or off-grid dimensions")
        return parts, bell

    def read(self, bodies, bell):
        """Recover grid coordinates from the native sections, without fitting a different profile."""
        if not isinstance(bodies, (tuple, list)) or (len(bodies), bell is not None) != self.layout:
            raise ValueError(f"{_PATH}: unexpected body count or bell presence")
        parts = list(bodies) + ([bell] if self.layout[1] else [])
        x, y, lengths, ticks = [0], [], [], []
        flare = None
        for i, (part, kind) in enumerate(zip(parts, self.kinds)):
            key = f"sections.{i}"
            if not isinstance(part, Mapping) or part.get("kind") != _BODY.get(kind, "flare_" + kind):
                raise ValueError(f"{_PATH}.{key}: wrong section type")
            parameter = self.parameter if kind in _BELLS else None
            params = part.get("profile_params", {})
            _keys(params, key, (parameter,) if parameter else ())
            if parameter:
                flare = _number(params[parameter], self.flare_key)
                lo, hi = self.ranges[self.flare_key]
                if not lo <= flare <= hi:
                    raise ValueError(f"{_PATH}.{self.flare_key}: outside permitted interval")
            length = _number(part.get("length_cm"), key + ".length_cm")
            tick = round(Decimal(str(length)) / self.axis)
            lengths.append(length)
            ticks.append(tick)
            x.append(x[-1] + tick)
            inlet = _number(part.get("d_in_cm"), key + ".d_in_cm")
            outlet = _number(part.get("d_out_cm"), key + ".d_out_cm")
            if i == 0:
                y.append(round(Decimal(str(inlet)) / self.bore))
            y.append(round(Decimal(str(outlet)) / self.bore))
            if inlet != self.bounds.diameter_at(y[i]) or outlet != self.bounds.diameter_at(y[i+1]):
                raise ValueError(f"{_PATH}.{key}: discontinuous or off-grid diameter")
            for nodes, chain in ((x, self.axial), (y, self.diameters)):
                for value, (lo, hi) in ((nodes[i], chain[0][i]), (nodes[i+1], chain[0][i+1]),
                                        (nodes[i+1] - nodes[i], chain[1][i])):
                    if not lo <= value <= hi:
                        raise ValueError(f"{_PATH}.{key}: incompatible landmark")
        if lengths != self._lengths(ticks):
            raise ValueError(f"{_PATH}: off-grid section length")
        return self._pack(x, y, flare)
