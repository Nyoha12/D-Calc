from __future__ import annotations

import copy
import hashlib
import json
import math
import random
from pathlib import Path
from typing import Any, Mapping

from ..geometry import DesignBuilder, GeometryValidator
from ..materials import MaterialDatabase
from .profile_bounds import ProfileBounds, clamp, number, search_space_errors

__all__ = ["SearchSpace", "search_space_errors"]

MULTI = "multisegment_body_plus_optional_bell"


class SearchSpace:
    TOPOLOGIES = ("cylinder_only", "cylinder_plus_bell", "truncated_cone", MULTI)

    def __init__(
        self,
        config: Mapping[str, Any],
        materials: MaterialDatabase | str | Path,
        rng_seed: int | None = None,
    ) -> None:
        self.config = copy.deepcopy(dict(config or {}))
        self.bounds = ProfileBounds(self.config)
        self.material_db = materials if isinstance(materials, MaterialDatabase) else MaterialDatabase.from_yaml(materials)
        self.rng = random.Random(rng_seed if rng_seed is not None else int((self.config.get("project") or {}).get("random_seed", 0)))
        self.builder = DesignBuilder()
        self.validator = GeometryValidator()
        self.allowed_material_ids = list(self.config.get("materials", {}).get("allowed_materials") or self.material_db.list_ids())
        if not self.allowed_material_ids:
            raise ValueError("materials: no materials available")
        try:
            records = [self.material_db.get(mid) for mid in self.allowed_material_ids]
        except KeyError as exc:
            raise ValueError(f"materials.allowed_materials: {exc}") from exc
        self.allowed_body_material_ids = [r.id for r in records if r.recommended_for_body] or self.allowed_material_ids
        self.allowed_bell_material_ids = [r.id for r in records if r.recommended_for_bell] or self.allowed_material_ids

        self.options = {}
        for count, bell in self.bounds.layouts:
            for topology in self._topologies(count, bell):
                self.options.setdefault(topology, []).append((count, bell))

    @staticmethod
    def _topologies(count, bell):
        if count > 1:
            return [MULTI]
        return ["cylinder_plus_bell"] if bell else ["cylinder_only", "truncated_cone"]

    def _allowed_topologies(self):
        return list(self.options)

    def sample_random(self) -> dict[str, Any]:
        if self.bounds.linked_profile is not None:
            return self._linked_trial("random_sample")
        return self._sample_topology(self.rng.choice(self._allowed_topologies()))

    def sample_wide(self, *, edges: bool = False) -> dict[str, Any]:
        """Draw across the full allowed intervals, without conventional-size priors."""
        bounds, rng = self.bounds, self.rng
        if bounds.linked_profile is not None:
            return self._linked_trial("coverage_edge" if edges else "coverage_wide", edges=edges)

        def draw(interval):
            return rng.choice(interval) if edges else rng.uniform(*interval)

        def diameter(interval):
            tick = rng.choice(interval) if edges else rng.randint(*interval)
            return bounds.diameter_at(tick)

        count, with_bell = rng.choice(bounds.layouts)
        bodies = []
        # With continuous, nondecreasing joints, independently drawing then
        # clamping each outlet piles up repeated diameters. Sample a multiset
        # uniformly: add the node index to turn <= into strict inequalities.
        if not (edges or bounds.steps or bounds.reverse or with_bell):
            lo, hi = bounds.grid
            chosen = sorted(rng.sample(range(lo, hi + count + 1), count + 1))
            joints = [bounds.diameter_at(t - i) for i, t in enumerate(chosen)]
            for inlet, outlet in zip(joints, joints[1:]):
                kind = rng.choice(("cylinder", "cone")) if inlet == outlet else "cone"
                bodies.append(dict(kind=kind, length_cm=draw(bounds.length),
                                   d_in_cm=inlet, d_out_cm=outlet, profile_params={},
                                   material_id=rng.choice(self.allowed_body_material_ids)))
            return self._offspring(bodies, None, "coverage_wide", [])
        for _ in range(count):
            kind = rng.choice(("cylinder", "cone"))
            inlet = diameter(bounds.grid)
            bodies.append(dict(kind=kind, length_cm=draw(bounds.length),
                               d_in_cm=inlet, d_out_cm=inlet if kind == "cylinder" else diameter(bounds.grid),
                               material_id=rng.choice(self.allowed_body_material_ids), profile_params={}))
        bell = None
        if with_bell:
            kind = rng.choice(bounds.bells)
            params = {}
            if kind == "flare_exponential":
                params["flare_parameter"] = draw(bounds.flare)
            if kind == "flare_powerlaw":
                params["power"] = draw(bounds.flare)
            bell = dict(kind=kind, length_cm=draw(bounds.bell_length),
                        d_in_cm=diameter(bounds.throat), d_out_cm=diameter(bounds.exit),
                        material_id=rng.choice(self.allowed_bell_material_ids), profile_params=params)
        return self._offspring(bodies, bell, "coverage_edge" if edges else "coverage_wide", [])

    def _draw(self, bounds, preferred):
        """Use conventional sizes as a prior only if that interval permits variation."""
        lo, hi = max(bounds[0], preferred[0]), min(bounds[1], preferred[1])
        return self.rng.uniform(lo, hi) if lo < hi else self.rng.uniform(*bounds)

    def _diameter(self, interval, preferred):
        lo = max(interval[0], math.ceil(preferred[0] / self.bounds.step))
        hi = min(interval[1], math.floor(preferred[1] / self.bounds.step))
        tick = self.rng.randint(lo, hi) if lo < hi else self.rng.randint(*interval)
        return self.bounds.diameter_at(tick)

    def _sample_topology(self, topology):
        n, with_bell = self.rng.choice(self.options[topology])
        bodies = []
        for i in range(n):
            kind = (self.rng.choice(["cylinder", "cone"]) if topology == MULTI
                    else "cone" if topology == "truncated_cone" else "cylinder")
            last = i == n - 1 and with_bell
            entry_range = self.bounds.throat if last and kind == "cylinder" else self.bounds.grid
            exit_range = self.bounds.throat if last else self.bounds.grid
            entry = (bodies[-1]["d_out_cm"] if i and self.rng.random() < .7
                     else self._diameter(entry_range, (2.5, 5.5)))
            outlet = self._diameter(exit_range, (2.5, 10.)) if kind == "cone" else entry
            bodies.append(dict(kind=kind, length_cm=self._draw(self.bounds.length, (20., 80.)),
                               d_in_cm=entry, d_out_cm=outlet, profile_params={},
                               material_id=self.rng.choice(self.allowed_body_material_ids)))
        bell = self._sample_bell() if with_bell else None
        return self._offspring(bodies, bell, "random_sample", [])

    def _sample_bell(self):
        kind = self.rng.choice(self.bounds.bells)
        params = {}
        if kind == "flare_exponential":
            params["flare_parameter"] = self._draw(self.bounds.flare, (1., 5.))
        elif kind == "flare_powerlaw":
            params["power"] = self._draw(self.bounds.flare, (1.2, 3.))
        return dict(kind=kind, d_out_cm=self._diameter(self.bounds.exit, (6., 20.)), profile_params=params,
                    length_cm=self._draw(self.bounds.bell_length, (6., 30.)), material_id=self.rng.choice(self.allowed_bell_material_ids))

    def _offspring(self, bodies, bell, origin, parents):
        """Give each trial a repeatable ID. Parent IDs describe lineage only."""
        return self.repair_genome(dict(id=f"candidate_{self.rng.getrandbits(96):024x}",
                                       body_segments=bodies, bell=bell,
                                       metadata=dict(origin=origin, parent_ids=parents)))

    def _linked_trial(self, origin, parents=(), *, edges=False):
        """Vary landmarks, then rebuild all the adjoining lengths and diameters."""
        profile, rng = self.bounds.linked_profile, self.rng
        count, with_bell = profile.layout

        def traits(parent):
            body, bell = parent["body_segments"], parent["bell"]
            values = profile.read(body, bell)
            sections = body + ([bell] if bell else [])
            return values, [seg["material_id"] for seg in sections]

        if len(parents) == 2:
            values, materials = traits(parents[0])
            other, alternatives = traits(parents[1])
            preferred = {key: rng.choice((value, other[key])) for key, value in values.items()}
            values = profile.draw(rng, preferred=preferred)
            materials = [rng.choice(pair) for pair in zip(materials, alternatives)]
        else:
            values = profile.draw(rng, edges=edges)
            materials = [rng.choice(self.allowed_body_material_ids) for _ in range(count)]
            if with_bell:
                materials.append(rng.choice(self.allowed_bell_material_ids))
            if parents:
                # Take one differing trait from an independent feasible draw.
                # Project the other coordinates back into their joint domain.
                preferred, inherited = traits(parents[0])
                options = [k for k in preferred if values[k] != preferred[k]]
                options.extend(i for i, mid in enumerate(inherited) if mid != materials[i])
                key = rng.choice(options) if options else None
                if key is not None:
                    if isinstance(key, int):
                        inherited[key] = materials[key]
                    else:
                        preferred[key] = values[key]
                if isinstance(key, str) and self.bounds.profile_key == "landmark_profile":
                    values = profile.draw(rng, preferred=preferred, priority=key)
                else:
                    values = profile.draw(rng, preferred=preferred)
                materials = inherited

        bodies, bell = profile.segments(values)
        for seg, mid in zip(bodies + ([bell] if bell else []), materials):
            seg["material_id"] = mid
        return self._offspring(bodies, bell, origin, [p["id"] for p in parents])

    def mutate(self, genome: Mapping[str, Any]) -> dict[str, Any]:
        parent = self.repair_genome(genome)
        if self.bounds.linked_profile is not None:
            return self._linked_trial("mutation", [parent])
        bodies, bell = parent["body_segments"], parent["bell"]
        n = len(bodies)
        actions = ["length", "diameter", "kind", "material"]
        if (n + 1, bool(bell)) in self.bounds.layouts:
            actions.append("split")
        if (n - 1, bool(bell)) in self.bounds.layouts:
            actions.append("merge")
        if (n, not bell) in self.bounds.layouts:
            actions.append("toggle_bell")
        if bell:
            actions.append("bell")
            if bodies[-1]["d_out_cm"] == bell["d_in_cm"]:
                bell.pop("d_in_cm")
        action = self.rng.choice(actions)
        i = self.rng.randrange(n)
        seg = bodies[i]
        if action == "length":
            seg["length_cm"] *= self.rng.uniform(.8, 1.2)
        elif action == "diameter":
            field = self.rng.choice(["d_in_cm", "d_out_cm"]) if seg["kind"] == "cone" else "d_in_cm"
            seg[field] += self.bounds.step * self.rng.choice([-3, -2, -1, 1, 2, 3])
        elif action == "kind":
            seg["kind"] = "cone" if seg["kind"] == "cylinder" else "cylinder"
        elif action == "material":
            seg["material_id"] = self.rng.choice(self.allowed_body_material_ids)
        elif action == "toggle_bell":
            bell = None if bell else self._sample_bell()
        elif action == "bell":
            self._mutate_bell(bell)
        elif action == "split":
            seg["length_cm"] /= 2
            mid = (seg["d_in_cm"] + seg["d_out_cm"]) / 2
            bodies[i:i+1] = [dict(seg, d_out_cm=mid), dict(seg, d_in_cm=mid)]
        elif action == "merge":
            i = min(i, n - 2)
            a, b = bodies[i:i+2]
            kind = "cylinder" if a["d_in_cm"] == b["d_out_cm"] else "cone"
            bodies[i:i+2] = [dict(a, length_cm=a["length_cm"] + b["length_cm"],
                                   kind=kind, d_out_cm=b["d_out_cm"])]
        return self._offspring(bodies, bell, "mutation", [parent["id"]])

    def _mutate_bell(self, bell):
        field = self.rng.choice(["length_cm", "d_out_cm", "kind", "material_id", "profile"])
        if field == "kind":
            bell["kind"] = self.rng.choice(self.bounds.bells)
            bell["profile_params"] = {}
        elif field == "material_id":
            bell[field] = self.rng.choice(self.allowed_bell_material_ids)
        elif field == "profile":
            key = "power" if bell["kind"] == "flare_powerlaw" else "flare_parameter"
            params = bell["profile_params"]
            params[key] = params.get(key, 2.) * self.rng.uniform(.8, 1.2)
        else:
            bell[field] *= self.rng.uniform(.8, 1.2)

    def crossover(self, genome_a: Mapping[str, Any], genome_b: Mapping[str, Any]) -> dict[str, Any]:
        a, b = self.repair_genome(genome_a), self.repair_genome(genome_b)
        if self.bounds.linked_profile is not None:
            return self._linked_trial("crossover", [a, b])
        if self.rng.random() < .5:
            a, b = b, a
        bodies, donor = a["body_segments"], b["body_segments"]
        # Exchange a suffix of equal size so the count/length family remains feasible.
        size = self.rng.randint(1, min(len(bodies), len(donor)))
        bodies[-size:] = donor[-size:]
        bell = a["bell"]
        if (len(bodies), bool(b["bell"])) in self.bounds.layouts and self.rng.random() < .5:
            bell = b["bell"]
        if bell:
            bell.pop("d_in_cm", None)
        return self._offspring(bodies, bell, "crossover", [a["id"], b["id"]])

    def repair_genome(self, genome: Mapping[str, Any]) -> dict[str, Any]:
        """Normalize a proposal once, without consuming any random state."""
        repaired = copy.deepcopy(dict(genome))
        bodies = repaired.get("body_segments")
        bell = repaired.get("bell")
        if not isinstance(bodies, list) or not bodies or not all(isinstance(s, dict) for s in bodies):
            raise ValueError("body_segments: non-empty list of segments required")
        if bell is not None and (not isinstance(bell, dict) or not bell):
            raise ValueError("bell: expected a segment or null")
        if (len(bodies), bool(bell)) not in self.bounds.layouts:
            raise ValueError("body_segments count or bell presence incompatible with search bounds")
        if any(s.get("kind") not in {"cylinder", "cone"} for s in bodies):
            raise ValueError("body_segments: cylinder or cone required")
        topology = self._topologies(len(bodies), bool(bell))[0]
        if len(bodies) == 1 and bodies[0]["kind"] == "cone":
            topology = MULTI if bell else "truncated_cone"
        repaired["topology"] = topology
        repaired["bell"] = bell
        if self.bounds.linked_profile is not None:
            # Fitting segments independently could move a locked landmark.
            self.bounds.linked_profile.read(bodies, bell)
            repaired.setdefault("metadata", {})[self.bounds.profile_key] = True
        else:
            if bell:
                self._repair_profile(bell)
            self.bounds.fit_lengths(bodies, bell)
            self._fit_diameters(bodies, bell)
        used = []
        for segment in bodies + ([bell] if bell else []):
            preferred = self.allowed_bell_material_ids if segment is bell else self.allowed_body_material_ids
            mid = segment.get("material_id") or preferred[0]
            if mid not in self.allowed_material_ids:
                raise ValueError(f"material_id {mid!r} is not allowed")
            if mid not in used:
                if len(used) < self.bounds.material_limit:
                    used.append(mid)
                else:
                    mid = used[0]
            segment["material_id"] = mid
            segment.setdefault("profile_params", {})
        repaired.setdefault("metadata", {})
        if not repaired.get("id"):
            repaired["id"] = self._profile_id(repaired)
        return repaired

    def _repair_profile(self, bell):
        kind = bell.get("kind")
        if kind not in self.bounds.bells:
            raise ValueError(f"bell.kind {kind!r} is not allowed")
        params = bell.get("profile_params", {})
        if kind == "flare_conical":
            bell["profile_params"] = {}
            return
        power = kind == "flare_powerlaw"
        key = "power" if power else "flare_parameter"
        default = 2. if power else 3.
        value = params.get(key, params.get("flare_parameter", default))
        lo, hi = self.bounds.flare
        bell["profile_params"] = {key: clamp(number(value, key), (max(lo, .05 if power else 1e-6), hi))}

    def _fit_diameters(self, bodies, bell):
        """Propagate admissible intervals backwards, then choose grid points forwards.

        Each segment contributes two nodes. At a node, flags say whether its
        diameter can be smaller or larger than that of the preceding node.
        """
        b = self.bounds
        nodes = []
        for s in bodies:
            nodes.append((s, "d_in_cm", b.grid, b.steps and b.constrict, b.steps and b.expand))
            cone = s["kind"] == "cone"
            nodes.append((s, "d_out_cm", b.grid, cone and b.reverse, cone))
        if bell:
            step = b.steps and "d_in_cm" in bell
            nodes.append((bell, "d_in_cm", b.throat, step and b.constrict, step and b.expand))
            nodes.append((bell, "d_out_cm", b.exit, b.reverse, True))

        intervals = [node[2] for node in nodes]
        for i in range(len(nodes)-1, 0, -1):
            smaller, larger = nodes[i][3:]
            lo, hi = intervals[i-1]
            lower, upper = intervals[i]
            intervals[i-1] = (lo if larger else max(lo, lower), hi if smaller else min(hi, upper))

        previous = None
        for (segment, key, _, smaller, larger), (lo, hi) in zip(nodes, intervals):
            if previous is not None:
                if not smaller:
                    lo = max(lo, previous)
                if not larger:
                    hi = min(hi, previous)
            value = segment.get(key, b.step * (previous or lo))
            previous = clamp(round(number(value, "diameter") / b.step), (lo, hi))
            segment[key] = b.diameter_at(previous)

    @staticmethod
    def _profile_id(genome):
        data = json.dumps([genome.get("body_segments"), genome.get("bell")], sort_keys=True)
        return "profile_" + hashlib.sha256(data.encode()).hexdigest()[:24]

    def decode(self, genome: Mapping[str, Any]) -> dict[str, Any]:
        repaired = self.repair_genome(genome)
        decoded = self.decode_unchecked(repaired)
        decoded["metadata"].update(topology=repaired["topology"], source="search_space_decode")
        return decoded

    def is_valid_genome(self, genome: Mapping[str, Any]) -> bool:
        try:
            design = self.builder.build(self.decode(genome))
            return not self.validator.validate(design, self.config)
        except (KeyError, ValueError, TypeError, OverflowError):
            return False

    def decode_unchecked(self, genome: Mapping[str, Any]) -> dict[str, Any]:
        segments = list(genome.get("body_segments", []))
        if genome.get("bell"):
            segments.append(genome["bell"])
        return {
            "id": str(genome.get("id") or self._profile_id(genome)),
            "segments": copy.deepcopy(segments),
            "metadata": copy.deepcopy(dict(genome.get("metadata") or {})),
        }
