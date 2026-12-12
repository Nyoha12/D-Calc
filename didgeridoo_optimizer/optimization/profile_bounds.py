"""Configuration-only feasibility checks shared by search and CLI preflight."""
from __future__ import annotations

import math
from decimal import Decimal
from typing import Any, Mapping


def number(value, name):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value)):
        raise ValueError(f"{name}: finite number required")
    return float(value)


def clamp(value, bounds):
    return min(max(value, bounds[0]), bounds[1])


def _section(config, key):
    part = config.get(key, {})
    if not isinstance(part, Mapping):
        raise ValueError(f"{key}: mapping required")
    return part


def _positive_int(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name}: positive integer required")
    return value


def _flag(section, name):
    value = section.get(name, True)
    if type(value) is not bool:
        raise ValueError(f"{name}: boolean required")
    return value


def _bounds(section, name, defaults, *, suffix="", allow_zero=False):
    lo = number(section.get("min" + suffix, defaults[0]), name)
    hi = number(section.get("max" + suffix, defaults[1]), name)
    if lo > hi or lo < 0 or (not allow_zero and lo == 0):
        raise ValueError(f"{name}: invalid minimum/maximum")
    return lo, hi


class ProfileBounds:
    """Precompute attainable counts and diameter grid intervals, not a Cartesian grid."""

    def __init__(self, config: Mapping[str, Any]):
        for name in ("waist_profile", "landmark_profile"):
            if name in config:
                raise ValueError(f"place {name} under geometry_constraints")
        geometry = _section(config, "geometry_constraints")
        body = _section(geometry, "body_segments")
        diameter = _section(geometry, "diameter_cm")
        topology = _section(config, "topology")
        materials = _section(config, "materials")
        self.material_limit = _positive_int(materials.get("max_distinct_materials_per_design", 1),
                                            "materials.max_distinct_materials_per_design")
        ids = materials.get("allowed_materials", [])
        if not isinstance(ids, (list, tuple)) or not all(isinstance(m, str) and m.strip() for m in ids):
            raise ValueError("materials.allowed_materials: expected a list of IDs")

        self.steps = _flag(geometry, "allow_steps")
        self.reverse = _flag(geometry, "allow_reverse_taper")
        self.constrict = _flag(geometry, "allow_local_constrictions")
        self.expand = _flag(geometry, "allow_local_expansions")
        count_key = "geometry_constraints.body_segments"
        low = _positive_int(body.get("min_count", 1), count_key + ".min_count")
        high = _positive_int(body.get("max_count", 12), count_key + ".max_count")
        if not low <= high <= 2048:
            raise ValueError(f"{count_key}: expected 1 <= min_count <= max_count <= 2048")
        self.length = _bounds(body, count_key, (2., 120.), suffix="_length_cm")
        self.total = _bounds(_section(geometry, "total_length_cm"),
                             "geometry_constraints.total_length_cm", (80., 250.))
        key = "geometry_constraints.diameter_cm"
        self.diameter = _bounds(diameter, key, (.5, 50.))
        self.step = number(diameter.get("step", .1), key + ".step")
        if self.step <= 0 or self.diameter[1] / self.step > 2**52:
            raise ValueError(f"{key}.step: positive, representable spacing required")
        self._step = Decimal(str(self.step))
        self.grid = self._interval(self.diameter, key)

        kinds = topology.get("allow_bell_types", ["conical", "exponential", "powerlaw"])
        if not isinstance(kinds, (tuple, list)) or not all(
                k in ("conical", "exponential", "powerlaw") for k in kinds):
            raise ValueError("topology.allow_bell_types: expected conical, exponential or powerlaw")
        self.bells = sorted({"flare_" + k for k in kinds}) if _flag(topology, "allow_bell") else []
        if self.bells:
            bell = _section(_section(config, "bell"), "geometry_constraints")

            def limits(key, defaults, zero=False):
                return _bounds(_section(bell, key), "bell.geometry_constraints." + key,
                               defaults, allow_zero=zero)

            self.bell_length = limits("length_cm", (0., 80.), True)
            self.flare = limits("flare_parameter", (.01, 20.))
            if "flare_exponential" in self.bells and not 1e-6 <= self.flare[1] <= 709:
                raise ValueError("bell.geometry_constraints.flare_parameter: invalid exponential range")
            if "flare_powerlaw" in self.bells and self.flare[1] < .05:
                raise ValueError("bell.geometry_constraints.flare_parameter: powerlaw requires max >= 0.05")
            self.throat = self._interval(limits("throat_diameter_cm", self.diameter),
                                         "bell.geometry_constraints.throat_diameter_cm")
            self.exit = self._interval(limits("exit_diameter_cm", self.diameter),
                                      "bell.geometry_constraints.exit_diameter_cm")
            if not self.reverse:
                self.throat = self.throat[0], min(self.throat[1], self.exit[1])
                if self.throat[0] > self.throat[1]:
                    raise ValueError("bell.geometry_constraints: throat exceeds exit with reverse taper disabled")

        self.layouts = []
        for n in range(low, high + 1):
            for bell in (False, True):
                if bell and not self.bells:
                    continue
                extra = self.bell_length if bell else (0., 0.)
                shortest = self._endpoint(n, self.length[0], extra[0], self.total[1])
                longest = self._endpoint(n, self.length[1], extra[1], self.total[0])
                if max(shortest, self.total[0]) > min(longest, self.total[1]):
                    continue
                if bell and (extra[1] == 0 or (extra[0] == 0 and shortest >= self.total[1])):
                    continue  # zero-length bell means absent
                self.layouts.append((n, bell))
        if not self.layouts:
            raise ValueError("geometry_constraints.total_length_cm: no feasible body_segments / bell lengths")

        self.waist = self.linked_profile = self.profile_key = None
        if "landmark_profile" in geometry:
            if "waist_profile" in geometry:
                raise ValueError("choose either landmark_profile or waist_profile")
            from .landmark_profile import LandmarkProfile

            self.profile_key = "landmark_profile"
            self.linked_profile = LandmarkProfile(geometry[self.profile_key], self)
        elif "waist_profile" in geometry:
            from .waist_profile import WaistProfile

            self.profile_key = "waist_profile"
            self.waist = self.linked_profile = WaistProfile(geometry[self.profile_key], self)
        if self.linked_profile is not None:
            self.layouts = [self.linked_profile.layout]

    @staticmethod
    def _endpoint(n, local, extra, threshold):
        # At a locked boundary use the same summation as Design.total_length_cm.
        value = n * local + extra
        if math.isclose(value, threshold, rel_tol=1e-12):
            return sum([local] * n + [extra])
        return value

    def _interval(self, bounds, key):
        lower = max(bounds[0], self.diameter[0])
        upper = min(bounds[1], self.diameter[1])
        first = math.ceil(Decimal(str(lower)) / self._step)
        last = math.floor(Decimal(str(upper)) / self._step)
        if first > last:
            raise ValueError(f"{key}: no diameter on the configured grid")
        return first, last

    def diameter_at(self, tick):
        return float(tick * self._step)

    def fit_lengths(self, bodies, bell):
        """Keep valid lengths. Distribute only the excess/deficit over available slack."""
        segments = list(bodies)
        limits = [self.length] * len(bodies)
        if bell:
            segments.append(bell)
            # Zero is the absence of a bell. Keep a positive share when fitting.
            lo, hi = self.bell_length
            if lo == 0:
                requested = number(bell["length_cm"], "bell.length_cm")
                lo = min(hi, .001, requested if requested > 0 else hi,
                         self.total[1] - sum([self.length[0]] * len(bodies)))
            limits.append((lo, hi))
        values = [clamp(number(s["length_cm"], "length_cm"), b)
                  for s, b in zip(segments, limits)]
        total = sum(values)
        target = clamp(total, self.total)
        if target != total:
            end = int(target > total)
            endpoint = [bounds[end] for bounds in limits]
            if target == sum(endpoint):
                values = endpoint
            else:
                margins = [limit - v for v, limit in zip(values, endpoint)]
                slack = sum(margins)
                if slack:
                    fraction = min(1., (target - total) / slack)
                    values = [clamp(v + margin * fraction, bounds)
                              for v, margin, bounds in zip(values, margins, limits)]
            # The validator sums binary floats; absorb any residual at a free joint.
            if sum(values) != target:
                for i in reversed(range(len(values))):
                    if limits[i][0] == limits[i][1]:
                        continue
                    # Compute the remainder in one rounding instead of adding
                    # a rounded total error to a much smaller dimension.
                    others = values[:i] + values[i+1:]
                    remainder = -math.fsum(others + [-target])
                    values[i] = clamp(remainder, limits[i])
                    if sum(values) == target:
                        break
            if not self.total[0] <= sum(values) <= self.total[1]:
                raise ValueError("geometry_constraints.total_length_cm cannot be represented within bounds")
        for segment, value in zip(segments, values):
            segment["length_cm"] = value


def search_space_errors(config: Mapping[str, Any]) -> list[str]:
    """Validate optimizer geometry before material loading or output creation."""
    try:
        ProfileBounds(config)
    except (ValueError, OverflowError) as exc:
        return [str(exc)]
    return []
