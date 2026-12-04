"""Observed world and trusted robot state (Executive side).

This module never sees simulator truth. Everything here comes from accepted
robot reports (with source, backend timestamp, entity and freshness) or from
explicit operator seeding of a scenario.
"""

from __future__ import annotations

import copy
import itertools
import math
import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from .catalog import (
    BATTERY_START_PCT,
    OBSERVATION_FRESH_S,
    ROBOTS,
    area_contains,
)
from .contracts import Observation
from .fleet_report import Capabilities

Clock = Callable[[], float]


@dataclass
class ObservationRecord:
    obs_id: str
    kind: str
    entity_id: str
    source: str  # robot id or "operator_seed"
    observed_at: float
    fresh_until: float
    attempt_id: Optional[str] = None
    area_id: Optional[str] = None
    route_id: Optional[str] = None
    location_id: Optional[str] = None
    label: Optional[str] = None
    attrs: dict = field(default_factory=dict)


@dataclass
class ObjectBelief:
    object_id: str
    label: str
    location_id: Optional[str]
    held_by: Optional[str]
    source: str
    observed_at: float
    fresh_until: float
    evidence: list[str] = field(default_factory=list)
    # B7: the latest map position an object_seen reported (attrs.xy_map), never from a planner. The Executive fills
    # it into the params of watch_robot, observe_object and fetch_object; None = no position observed.
    xy_map: Optional[list[float]] = None
    sigma: Optional[float] = None  # metres, as the robot reported it
    sources: list[str] = field(default_factory=list)  # what measured it, as the robot reported it
    stamp: Optional[float] = None  # the measurement's own time, as the robot reported it
    xy_at: Optional[float] = None  # backend time the position was accepted
    xy_obs_id: Optional[str] = None  # the observation record that carried it


SOURCE_MAX = 8
SOURCE_MAX_CHARS = 64


def map_estimate(attrs: dict) -> Optional[dict]:
    """B7: the map position an object_seen carries, or None when attrs.xy_map is absent or not two finite numbers.

    attrs.xy_map = [x, y] in metres in the shared map's frame; optional sigma (finite, >= 0, metres), sources (a list
    of strings, bounded) and stamp (finite). A malformed optional field is dropped, never guessed."""
    xy = attrs.get("xy_map")
    if not (isinstance(xy, (list, tuple)) and len(xy) == 2 and all(_finite(v) for v in xy)):
        return None
    sigma = attrs.get("sigma")
    sources = attrs.get("sources")
    stamp = attrs.get("stamp")
    return {
        "xy_map": [float(xy[0]), float(xy[1])],
        "sigma": float(sigma) if _finite(sigma) and sigma >= 0 else None,
        "sources": [s[:SOURCE_MAX_CHARS] for s in sources if isinstance(s, str)][:SOURCE_MAX]
        if isinstance(sources, list) else [],
        "stamp": float(stamp) if _finite(stamp) else None,
    }


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def object_estimate(b: Optional[ObjectBelief]) -> Optional[dict]:
    """B7: what the Executive puts in an envelope's params.object_estimate (None when no position is known)."""
    if b is None or b.xy_map is None:
        return None
    return {"object_id": b.object_id, "label": b.label, "xy_map": list(b.xy_map), "sigma": b.sigma,
            "sources": list(b.sources), "stamp": b.stamp, "obs_id": b.xy_obs_id}


@dataclass
class RouteBelief:
    route_id: str
    status: str  # clear | blocked
    source: str
    observed_at: float
    fresh_until: float
    evidence: str = ""


@dataclass
class MapRecord:
    """A saved map, taken only from the area_mapped observation of a succeeded map_area (A8)."""

    id: str  # unique per record; the shared map's epoch
    seq: int  # 1, 2, ... within this world; the shared map's revision
    area_id: str
    coverage: float
    map_ref: dict  # {id, path relative to the fleet's root, sha256 of the image}
    robot_id: str
    attempt_id: Optional[str]
    observed_at: float
    source: str
    evidence: str = "simulated"  # A8: shared_map.map_evidence of the fleet that reported it
    agent: bool = False  # A8: an agent fleet's map (its file is under HIVE_AGENT_ROOT, not the Hive repo)


@dataclass
class RobotState:
    robot_id: str
    location_id: Optional[str]  # A8: None = unknown (an agent fleet reported none)
    battery_pct: Optional[float] = BATTERY_START_PCT  # A8: None = unknown (not measured by the agent)
    health: str = "ok"  # ok | fault
    available: bool = True
    current_attempt_id: Optional[str] = None
    carried_object: Optional[str] = None
    last_update: float = 0.0
    capabilities: Optional[Capabilities] = None  # A8: the robot's fleet-report capabilities, if any


class ObservedWorld:
    def __init__(self, clock: Clock = time.time):
        self.clock = clock
        self.version = 0
        self.reports: list[ObservationRecord] = []
        self.objects: dict[str, ObjectBelief] = {}
        self.absences: dict[tuple[str, str], ObservationRecord] = {}
        self.routes: dict[str, RouteBelief] = {}
        self.images: list[ObservationRecord] = []
        self.maps: list[MapRecord] = []
        self._ids = itertools.count(1)

    # ------------------------------------------------------------ ingestion
    def accept(self, obs: Observation, source: str, attempt_id: Optional[str] = None) -> ObservationRecord:
        now = self.clock()
        rec = ObservationRecord(
            obs_id=f"obs-{next(self._ids)}", kind=obs.kind, entity_id=obs.entity_id, source=source,
            observed_at=now, fresh_until=now + OBSERVATION_FRESH_S, attempt_id=attempt_id,
            area_id=obs.area_id, route_id=obs.route_id, location_id=obs.location_id,
            label=obs.label, attrs=dict(obs.attrs),
        )
        self.reports.append(rec)
        if obs.kind == "object_seen":
            prev = self.objects.get(obs.entity_id)
            belief = ObjectBelief(
                object_id=obs.entity_id, label=obs.label or (prev.label if prev else "unknown"),
                location_id=obs.location_id, held_by=obs.attrs.get("held_by"), source=source,
                observed_at=now, fresh_until=rec.fresh_until,
                evidence=((prev.evidence if prev else []) + [rec.obs_id])[-8:],
            )
            est = map_estimate(obs.attrs)
            if est is not None:  # B7: a new position replaces the old one
                belief.xy_map, belief.sigma, belief.sources, belief.stamp = (
                    est["xy_map"], est["sigma"], est["sources"], est["stamp"])
                belief.xy_at, belief.xy_obs_id = now, rec.obs_id
            elif prev is not None and prev.xy_map is not None and prev.location_id == obs.location_id:
                # A sighting without a position (inspect_area) keeps the last one while the place is the same.
                belief.xy_map, belief.sigma, belief.sources, belief.stamp = (
                    prev.xy_map, prev.sigma, prev.sources, prev.stamp)
                belief.xy_at, belief.xy_obs_id = prev.xy_at, prev.xy_obs_id
            self.objects[obs.entity_id] = belief
            if obs.area_id and obs.label:
                self.absences.pop((obs.area_id, obs.label), None)
        elif obs.kind == "object_absent":
            key = (obs.area_id or obs.entity_id, obs.label or "")
            self.absences[key] = rec
            # A fresh absence report invalidates beliefs of that label in that area.
            for oid, belief in list(self.objects.items()):
                if belief.label == obs.label and belief.held_by is None and area_contains(
                    obs.area_id or "", belief.location_id
                ):
                    del self.objects[oid]
        elif obs.kind in ("route_clear", "route_blocked"):
            rid = obs.route_id or obs.entity_id
            self.routes[rid] = RouteBelief(
                rid, "clear" if obs.kind == "route_clear" else "blocked", source, now,
                rec.fresh_until, rec.obs_id,
            )
        elif obs.kind == "image":
            self.images.append(rec)
        self.version += 1
        return rec

    def record_map(self, obs: Observation, source: str, attempt_id: Optional[str], *,
                   evidence: str = "simulated", agent: bool = False) -> MapRecord:
        """Record a saved map. The caller has checked the evidence (executive.map_report)."""
        seq = len(self.maps) + 1
        rec = MapRecord(
            id=f"map-{seq}-{secrets.token_hex(4)}", seq=seq, area_id=obs.area_id or "",
            coverage=float(obs.attrs["coverage"]), map_ref=dict(obs.attrs["map_ref"]), robot_id=source,
            attempt_id=attempt_id, observed_at=self.clock(), source=source, evidence=evidence, agent=agent,
        )
        self.maps.append(rec)
        self.version += 1
        return rec

    def set_possession(self, object_id: str, robot_id: Optional[str], location_id: Optional[str],
                       source: str, evidence: str) -> None:
        now = self.clock()
        prev = self.objects.get(object_id)
        label = prev.label if prev else object_id.rsplit("_", 1)[0]
        belief = ObjectBelief(
            object_id, label, location_id, robot_id, source, now, now + OBSERVATION_FRESH_S,
            ((prev.evidence if prev else []) + [evidence])[-8:],
        )
        if prev is not None and prev.xy_map is not None and prev.location_id == location_id:
            # B7: a pick or fetch where the object was keeps its last map position; a move to another place drops it.
            belief.xy_map, belief.sigma, belief.sources, belief.stamp = prev.xy_map, prev.sigma, prev.sources, prev.stamp
            belief.xy_at, belief.xy_obs_id = prev.xy_at, prev.xy_obs_id
        self.objects[object_id] = belief
        self.version += 1

    # ------------------------------------------------------------- queries
    def is_fresh(self, fresh_until: float) -> bool:
        return self.clock() <= fresh_until

    def instances(self, label: str, area_id: Optional[str] = None, fresh_only: bool = True) -> list[ObjectBelief]:
        out = []
        for b in self.objects.values():
            if b.label != label:
                continue
            if fresh_only and not self.is_fresh(b.fresh_until):
                continue
            if area_id and b.held_by is None and not area_contains(area_id, b.location_id):
                continue
            out.append(b)
        return sorted(out, key=lambda b: b.object_id)

    def route_status(self, route_id: str) -> Optional[str]:
        b = self.routes.get(route_id)
        if b is None or not self.is_fresh(b.fresh_until):
            return None
        return b.status

    def absence(self, area_id: str, label: str) -> Optional[ObservationRecord]:
        rec = self.absences.get((area_id, label))
        if rec and self.is_fresh(rec.fresh_until):
            return rec
        return None

    def image_for(self, area_id: str, since: float = 0.0) -> Optional[ObservationRecord]:
        for rec in reversed(self.images):
            if rec.area_id == area_id and rec.observed_at >= since:
                return rec
        return None

    def latest_map(self, area_id: Optional[str] = None) -> Optional[MapRecord]:
        for rec in reversed(self.maps):
            if area_id is None or rec.area_id == area_id:
                return rec
        return None

    def map_for(self, area_id: str, since: float = 0.0) -> Optional[MapRecord]:
        for rec in reversed(self.maps):
            if rec.area_id == area_id and rec.observed_at >= since:
                return rec
        return None

    def snapshot(self) -> dict:
        now = self.clock()
        return {
            "version": self.version,
            "objects": [dict(asdict(b), fresh=b.fresh_until >= now) for b in self.objects.values()],
            "routes": [dict(asdict(r), fresh=r.fresh_until >= now) for r in self.routes.values()],
            "absences": [asdict(r) for r in self.absences.values()],
            "images": [asdict(r) for r in self.images[-10:]],
            "maps": [asdict(m) for m in self.maps[-10:]],
            "reports": [asdict(r) for r in self.reports],
        }

    def copy(self) -> "ObservedWorld":
        return copy.deepcopy(self)


def initial_robot_states(clock: Clock = time.time) -> dict[str, RobotState]:
    return {
        rid: RobotState(rid, d.start_location, last_update=clock()) for rid, d in ROBOTS.items()
    }
