"""Simulator truth and fake skill semantics.

ONLY fake skill implementations (the fake gateway and the ROS 2 fake action
servers) may import this module. The Executive, planner, validator and UI work
from the observed world. A test enforces that the planning context never
contains simulator-only fields.

This module is deliberately standalone (stdlib only) so the ROS 2 fake action
servers in ``ros/hive_fake_robots`` reuse the exact same semantics.
"""

from __future__ import annotations

import copy
import hashlib
import os
import random
import math
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# Duplicated minimal fixture (kept standalone for ROS reuse; a test checks it
# matches hive_exec.catalog).
START_LOCATIONS = {"camera_01": "camera_post", "lidar_01": "lidar_post", "gripper_01": "dropoff_zone"}
SKILLS = {
    "camera_01": {"inspect_area", "capture_image", "navigate_to", "find_object", "observe_object", "locate_self"},
    "lidar_01": {"scan_route", "navigate_to", "map_area", "watch_robot"},
    "gripper_01": {"pick_object", "place_object", "navigate_to", "locate_self", "fetch_object"},
}
OBSERVABLE_AREAS = {"camera_01": {"work_area", "pickup_zone"}}
OBSERVABLE_ROUTES = {"lidar_01": {"pickup_corridor"}}
MAP_AREAS = {"lidar_01": {"arena"}}
REACHABLE = {
    "camera_01": {"camera_post"},
    "lidar_01": {"lidar_post"},
    "gripper_01": {"dropoff_zone", "pickup_zone"},
}
ROUTES = {"pickup_corridor": ("dropoff_zone", "pickup_zone")}
WITHIN = {"pickup_zone": "work_area"}
PAYLOAD_LIMIT = {"gripper_01": 0.25}
DURATION_S = {"navigate_to": 4.0, "inspect_area": 3.0, "capture_image": 2.0, "scan_route": 3.0,
              "pick_object": 3.0, "place_object": 2.0, "map_area": 6.0,
              "find_object": 8.0, "watch_robot": 3.0, "locate_self": 2.0, "observe_object": 4.0, "fetch_object": 6.0}
ENERGY_PCT = {"navigate_to": 3.0, "inspect_area": 1.0, "capture_image": 0.5, "scan_route": 1.0,
              "pick_object": 2.0, "place_object": 1.0, "map_area": 4.0,
              "find_object": 3.0, "watch_robot": 1.0, "locate_self": 0.5, "observe_object": 1.0, "fetch_object": 3.0}
BATTERY_START = 80.0

# B7: synthetic map positions (metres, the synthetic map's frame) of the named places, inside the free part of the
# 4.0 x 3.0 m synthetic arena. Objects and robots stand at their place's point; a second object at the same place
# stands 0.2 m further along x. Never sensor data: every find/observe/locate result says synthetic.
PLACE_XY = {"pickup_zone": (2.8, 1.8), "work_area": (2.3, 1.3), "dropoff_zone": (0.7, 2.2),
            "camera_post": (3.4, 0.5), "lidar_post": (1.9, 0.4)}
OBJECT_SPACING_M = 0.2
FIND_SIGMA_M, OBSERVE_SIGMA_M, LOCATE_SIGMA_M = 0.10, 0.05, 0.05  # synthetic position uncertainty
SELF_LOCALIZING = {"camera_01"}  # locates itself (visual odometry); the others need a peer watching them

# Object pool for the random world (synthetic masses). PROFILE_MASS_KG mirrors
# catalog.OBJECT_PROFILES (a test checks it); UNKNOWN_MASS_KG are labels with no trusted
# profile, so the planner meets objects it can find but must not carry.
PROFILE_MASS_KG = {"red_block": 0.10, "blue_block": 0.10, "green_block": 0.10, "duck": 0.05, "tennis_ball": 0.06,
                   "traffic_cone": 0.20, "rc_car": 1.20, "cardboard_box": 0.40, "water_bottle": 0.50}
UNKNOWN_MASS_KG = {"mystery_crate": 0.30, "plush_toy": 0.08, "coffee_mug": 0.30}
WORLD_KINDS = ("fixed", "random")
RANDOM_OBJECTS = (1, 6)  # never empty
RANDOM_RED_P = 0.52  # operators mostly try "find the red box": a red block is common, not certain
RANDOM_TWO_RED_P = 0.17  # of worlds with a red block, how many have two (ambiguous target)
RANDOM_OBJECT_LOCATIONS = ("pickup_zone", "work_area")  # camera-observable; gripper reaches only pickup_zone
RANDOM_GRIPPER_STARTS = ("dropoff_zone", "pickup_zone")
RANDOM_BLOCKED_P = 0.25
RANDOM_DUPLICATE_P = 0.2
RANDOM_BATTERY_PCT = (35.0, 100.0)

KNOWN_FAULTS = {
    "route_blocked": "Obstacle in pickup_corridor (scan reports blocked; navigation fails).",
    "block_missing": "No red block exists in the work area.",
    "two_red_blocks": "Two red blocks in the work area (ambiguous target).",
    "gripper_unavailable": "gripper_01 reports unavailable.",
    "nav_fault_after_pickup": "First navigation while carrying an object fails (motor stall); robot keeps the object.",
    "gripper_fault_after_pickup": "gripper_01 develops a fault right after a successful pick; keeps holding the object.",
    "uncertain_place": "place_object returns an uncertain outcome.",
    "hang_navigate": "navigate_to never finishes until canceled.",
    "hang_scan": "scan_route never finishes until canceled.",
    "low_battery_gripper": "gripper_01 battery drops to 24% (below transport work + 20% reserve).",
    "map_incomplete": "map_area stops at 60% coverage (COVERAGE_INCOMPLETE, partial map saved); persists.",
}

# Synthetic occupancy map written by the fake map_area (A8). 80 x 60 cells at 0.05 m = the 4.0 x 3.0 m
# arena. It is labelled synthetic in the PGM header, the YAML and the result; it is never sensor data.
MAP_W, MAP_H, MAP_RES = 80, 60, 0.05
MAP_FREE, MAP_UNKNOWN, MAP_OCCUPIED = 254, 205, 0  # map_saver trinary shades
MAP_COVERAGE_TARGET = 0.95
MAP_PARTIAL_FROM_COL = 48  # map_incomplete: columns 48..79 stay unknown, giving 0.60 coverage


def sim_map_root() -> Path:
    """Where fake map files go: HIVE_SIM_MAP_ROOT (tests) or the Hive repo root."""
    env = os.environ.get("HIVE_SIM_MAP_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[3]


def _safe_name(text: str, fallback: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", text or "").lstrip(".")
    return name[:80] or fallback


def _synthetic_grid(partial: bool) -> list[list[int]]:
    """Rows bottom-first (row 0 is y = origin). Walls on the border, one box near the origin."""
    grid = [[MAP_FREE] * MAP_W for _ in range(MAP_H)]
    for y in range(MAP_H):
        for x in range(MAP_W):
            if x in (0, MAP_W - 1) or y in (0, MAP_H - 1) or (10 <= x <= 15 and 6 <= y <= 11):
                grid[y][x] = MAP_OCCUPIED
            if (60 <= x and 48 <= y) or (partial and x >= MAP_PARTIAL_FROM_COL):
                grid[y][x] = MAP_UNKNOWN
    return grid


def write_synthetic_map(root: Path, run_id: str, stem: str, partial: bool) -> tuple[dict[str, str], float]:
    """Write <root>/runs/sim_maps/<run>/<stem>.synthetic.{pgm,yaml}; return (map_ref, coverage)."""
    grid = _synthetic_grid(partial)
    body = bytes(v for row in reversed(grid) for v in row)  # PGM rows are top-first
    coverage = round(1 - body.count(MAP_UNKNOWN) / len(body), 4)
    rel = Path("runs") / "sim_maps" / _safe_name(run_id, "norun") / f"{stem}.synthetic.pgm"
    pgm = root / rel
    pgm.parent.mkdir(parents=True, exist_ok=True)
    data = b"P5\n# synthetic HIVE fake-fleet map (not sensor data)\n%d %d\n255\n" % (MAP_W, MAP_H) + body
    pgm.write_bytes(data)
    pgm.with_suffix(".yaml").write_text(
        "# synthetic HIVE fake-fleet map (not sensor data)\n"
        f"image: {pgm.name}\nmode: trinary\nresolution: {MAP_RES}\norigin: [0.0, 0.0, 0.0]\n"
        "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n")
    return {"id": stem, "path": rel.as_posix(), "sha256": hashlib.sha256(data).hexdigest()}, coverage


def _within(area: str, loc: Optional[str]) -> bool:
    return loc is not None and (loc == area or WITHIN.get(loc) == area)


@dataclass
class Outcome:
    status: str  # succeeded | failed | uncertain
    result: dict[str, Any] = field(default_factory=dict)
    error: Optional[dict[str, str]] = None
    observations: list[dict[str, Any]] = field(default_factory=list)
    energy_used_pct: float = 0.0


class FakeWorld:
    """Hidden simulator truth for one run."""

    def __init__(self, faults: Optional[list[str]] = None, seed: Optional[int] = None, world: str = "fixed",
                 run_id: str = ""):
        if world not in WORLD_KINDS:
            raise ValueError(f"unknown world {world!r} (expected one of {list(WORLD_KINDS)})")
        _check_seed(seed)
        self.kind = world
        self.run_id = run_id  # names the folder of the synthetic maps this run writes
        self.maps_written = 0
        self.seed: Optional[int] = None
        self.objects: dict[str, dict[str, Any]] = {
            "red_block_1": {"label": "red_block", "location_id": "pickup_zone", "held_by": None, "mass_kg": 0.10},
        }
        self.obstacles: set[str] = set()
        self.robots: dict[str, dict[str, Any]] = {
            rid: {"location_id": loc, "battery_pct": BATTERY_START, "carried": None, "health": "ok", "available": True}
            for rid, loc in START_LOCATIONS.items()
        }
        self.watches: dict[str, str] = {}  # B7: watched robot -> the robot watching it (watch_robot)
        if world == "random":
            self.seed = secrets.randbits(32) if seed is None else seed
            self._randomize(random.Random(self.seed))
        self.faults: set[str] = set()
        for f in faults or []:
            self.inject(f)

    def _randomize(self, rng: random.Random) -> None:
        """Every random choice goes through ``rng`` (seeded), so a seed replays the world."""
        # red_block is drawn on its own (RANDOM_RED_P / RANDOM_TWO_RED_P); the other slots come
        # from the rest of the pool, profiled and profile-less alike, with some duplicates.
        pool = sorted(set(PROFILE_MASS_KG) - {"red_block"}) + sorted(UNKNOWN_MASS_KG)
        n = rng.randint(*RANDOM_OBJECTS)
        reds = 0 if rng.random() >= RANDOM_RED_P else (2 if rng.random() < RANDOM_TWO_RED_P else 1)
        labels: list[str] = ["red_block"] * min(reds, n)
        others: list[str] = []
        while len(labels) + len(others) < n:
            dup = others and rng.random() < RANDOM_DUPLICATE_P
            others.append(rng.choice(others) if dup else rng.choice(pool))
        labels += others
        rng.shuffle(labels)
        objects: dict[str, dict[str, Any]] = {}
        for label in labels:
            oid = _next_id(objects, label)
            objects[oid] = {"label": label, "location_id": rng.choice(RANDOM_OBJECT_LOCATIONS), "held_by": None,
                            "mass_kg": PROFILE_MASS_KG.get(label, UNKNOWN_MASS_KG.get(label))}
        self.objects = objects
        self.obstacles = {"pickup_corridor"} if rng.random() < RANDOM_BLOCKED_P else set()
        self.robots["gripper_01"]["location_id"] = rng.choice(RANDOM_GRIPPER_STARTS)
        for rid in sorted(self.robots):
            self.robots[rid]["battery_pct"] = round(rng.uniform(*RANDOM_BATTERY_PCT), 1)

    # ------------------------------------------------------------- faults
    def inject(self, fault: str) -> None:
        if fault not in KNOWN_FAULTS:
            raise ValueError(f"unknown fault {fault}")
        self.faults.add(fault)
        if fault == "route_blocked":
            self.obstacles.add("pickup_corridor")
        elif fault == "block_missing":
            self.objects = {k: v for k, v in self.objects.items() if v["label"] != "red_block" or v["held_by"]}
        elif fault == "two_red_blocks" and self.kind == "fixed":
            # exactly as before random worlds existed: red_block_2 joins (or replaces) at pickup_zone
            self.objects["red_block_2"] = {"label": "red_block", "location_id": "pickup_zone", "held_by": None,
                                           "mass_kg": 0.10}
        elif fault == "two_red_blocks":
            # a random world tops up to at least two free red blocks
            while sum(o["label"] == "red_block" and o["held_by"] is None for o in self.objects.values()) < 2:
                self.objects[_next_id(self.objects, "red_block")] = {
                    "label": "red_block", "location_id": "pickup_zone", "held_by": None, "mass_kg": 0.10}
        elif fault == "gripper_unavailable":
            self.robots["gripper_01"]["available"] = False
        elif fault == "low_battery_gripper":
            self.robots["gripper_01"]["battery_pct"] = 24.0

    def hangs(self, skill: str) -> bool:
        return (skill == "navigate_to" and "hang_navigate" in self.faults) or (
            skill == "scan_route" and "hang_scan" in self.faults)

    # ------------------------------------------------------------- status
    def status(self, robot_id: str) -> dict[str, Any]:
        r = self.robots[robot_id]
        return {"robot_id": robot_id, "location_id": r["location_id"], "battery_pct": round(r["battery_pct"], 2),
                "health": r["health"], "available": r["available"] and r["health"] == "ok",
                "carried_object": r["carried"], "capabilities": self.capabilities(robot_id)}

    @staticmethod
    def capabilities(robot_id: str) -> dict[str, Any]:
        """B7: the fake robot's fleet-report capabilities (hive.capabilities.v1): every skill it serves, ready,
        with all of its catalog ids, so the report narrows nothing the catalog offers."""
        return {"schema": "hive.capabilities.v1",
                "skills": {s: {"ready": True} for s in sorted(SKILLS[robot_id])},
                "areas": sorted(OBSERVABLE_AREAS.get(robot_id, ())),
                "routes": sorted(OBSERVABLE_ROUTES.get(robot_id, ())),
                "places": sorted(REACHABLE[robot_id]),
                "map_areas": sorted(MAP_AREAS.get(robot_id, ())),
                "place_locations": sorted(REACHABLE[robot_id]) if "place_object" in SKILLS[robot_id] else []}

    # ------------------------------------------------------ B7 positions
    def object_xy(self, oid: str) -> list[float]:
        """Synthetic map position of a truth object: its place's point, 0.2 m along x per earlier object there."""
        loc = self.objects[oid]["location_id"]
        x, y = PLACE_XY.get(loc, PLACE_XY["work_area"])
        k = sum(1 for other, o in sorted(self.objects.items()) if other < oid and o["location_id"] == loc)
        return [round(x + OBJECT_SPACING_M * k, 3), y]

    def robot_xy(self, robot_id: str) -> list[float]:
        x, y = PLACE_XY.get(self.robots[robot_id]["location_id"], PLACE_XY["work_area"])
        return [x, y]

    # ------------------------------------------------- local preconditions
    def precheck(self, robot_id: str, skill: str, params: dict[str, Any]) -> Optional[dict[str, str]]:
        """Robot-local precondition check before accepting a goal (reject on failure)."""
        r = self.robots.get(robot_id)
        if r is None:
            return {"code": "unknown_robot", "message": robot_id}
        if skill not in SKILLS[robot_id]:
            return {"code": "unsupported_skill", "message": f"{robot_id} cannot {skill}"}
        if not r["available"] or r["health"] != "ok":
            return {"code": "robot_unavailable", "message": f"{robot_id} is unavailable ({r['health']})"}
        if r["battery_pct"] < ENERGY_PCT[skill]:
            return {"code": "battery_low", "message": "insufficient battery"}
        loc = r["location_id"]
        if skill == "navigate_to":
            target = params.get("location_id")
            if target not in REACHABLE[robot_id]:
                return {"code": "unreachable", "message": f"{target} not reachable"}
            if target != loc:
                route = params.get("route_id")
                ends = ROUTES.get(route or "")
                if not ends or {loc, target} != set(ends):
                    return {"code": "no_route", "message": f"no route {route} from {loc} to {target}"}
        elif skill in ("inspect_area", "capture_image"):
            if params.get("area_id") not in OBSERVABLE_AREAS.get(robot_id, set()):
                return {"code": "not_observable", "message": f"cannot observe {params.get('area_id')}"}
        elif skill == "scan_route":
            if params.get("route_id") not in OBSERVABLE_ROUTES.get(robot_id, set()):
                return {"code": "not_observable", "message": f"cannot scan {params.get('route_id')}"}
        elif skill == "map_area":
            if params.get("area_id") not in MAP_AREAS.get(robot_id, set()):
                return {"code": "not_mappable", "message": f"cannot map {params.get('area_id')}"}
        elif skill == "pick_object":
            if r["carried"]:
                return {"code": "already_holding", "message": f"holding {r['carried']}"}
        elif skill == "place_object":
            if r["carried"] != params.get("object_id"):
                return {"code": "not_holding", "message": f"not holding {params.get('object_id')}"}
            if params.get("location_id") != loc:
                return {"code": "wrong_location", "message": f"at {loc}, not {params.get('location_id')}"}
        elif skill == "find_object":
            if not params.get("query") or not params.get("label") or not params.get("object_id"):
                return {"code": "bad_params", "message": "find_object needs query plus the Executive's label and "
                                                         "object_id"}
        elif skill in ("watch_robot", "observe_object"):
            other = params.get("robot_id" if skill == "watch_robot" else "helper_id")
            if other not in self.robots or other == robot_id:
                return {"code": "bad_target", "message": f"{robot_id} cannot {skill} with {other}"}
        elif skill == "fetch_object" and r["carried"]:
            return {"code": "already_holding", "message": f"holding {r['carried']}"}
        if skill in ("watch_robot", "observe_object", "fetch_object") and not _estimate_ok(params):
            return {"code": "no_object_estimate", "message": f"{skill} needs the Executive's object_estimate"}
        return None

    # ------------------------------------------------------------ execute
    def execute(self, robot_id: str, skill: str, params: dict[str, Any], attempt_id: str = "") -> Outcome:
        """Apply the skill at its commit point and return the robot's report."""
        r = self.robots[robot_id]
        energy = ENERGY_PCT[skill]
        r["battery_pct"] = max(0.0, r["battery_pct"] - energy)
        loc = r["location_id"]

        if skill == "navigate_to":
            target = params["location_id"]
            route = params.get("route_id")
            if target == loc:
                return Outcome("succeeded", {"location_id": loc}, energy_used_pct=energy)
            if route in self.obstacles:
                return Outcome("failed", {"location_id": loc},
                               {"code": "route_blocked", "message": f"{route} blocked"},
                               [{"kind": "route_blocked", "entity_id": route, "route_id": route}], energy)
            if r["carried"] and "nav_fault_after_pickup" in self.faults:
                self.faults.discard("nav_fault_after_pickup")
                return Outcome("failed", {"location_id": loc, "carried_object": r["carried"]},
                               {"code": "motor_stall", "message": "drive motor stalled; robot stopped in place"},
                               [], energy)
            r["location_id"] = target
            if r["carried"]:
                self.objects[r["carried"]]["location_id"] = target
            return Outcome("succeeded", {"location_id": target, "carried_object": r["carried"]}, energy_used_pct=energy)

        if skill == "inspect_area":
            area, label = params["area_id"], params["object_query"]["label"]
            seen = [(oid, o) for oid, o in sorted(self.objects.items())
                    if o["label"] == label and o["held_by"] is None and _within(area, o["location_id"])]
            if not seen:
                obs = [{"kind": "object_absent", "entity_id": f"{area}:{label}", "area_id": area, "label": label}]
            else:
                obs = [{"kind": "object_seen", "entity_id": oid, "area_id": area, "label": o["label"],
                        "location_id": o["location_id"], "attrs": {"profile": o["label"], "confidence": 0.95}}
                       for oid, o in seen]
            return Outcome("succeeded", {"found": [oid for oid, _ in seen]}, observations=obs, energy_used_pct=energy)

        if skill == "capture_image":
            area = params["area_id"]
            return Outcome("succeeded", {"image_ref": f"synthetic://{robot_id}/{area}"},
                           observations=[{"kind": "image", "entity_id": f"image:{area}", "area_id": area,
                                          "attrs": {"image_ref": f"synthetic://{robot_id}/{area}"}}],
                           energy_used_pct=energy)

        if skill == "scan_route":
            route = params["route_id"]
            kind = "route_blocked" if route in self.obstacles else "route_clear"
            return Outcome("succeeded", {"route_id": route, "status": kind.split("_")[1]},
                           observations=[{"kind": kind, "entity_id": route, "route_id": route}], energy_used_pct=energy)

        if skill == "pick_object":
            oid = params["object_id"]
            o = self.objects.get(oid)
            if o is None or o["held_by"] or o["location_id"] != loc:
                return Outcome("failed", {}, {"code": "object_not_present", "message": f"{oid} not at {loc}"},
                               energy_used_pct=energy)
            if o["mass_kg"] > PAYLOAD_LIMIT.get(robot_id, 0.0):
                return Outcome("failed", {}, {"code": "over_payload", "message": "too heavy"}, energy_used_pct=energy)
            o["held_by"], r["carried"] = robot_id, oid
            if "gripper_fault_after_pickup" in self.faults:
                r["health"] = "fault"
            return Outcome("succeeded", {"object_id": oid, "held": True, "location_id": loc}, energy_used_pct=energy)

        if skill == "place_object":
            oid, target = params["object_id"], params["location_id"]
            o = self.objects[oid]
            o["held_by"], o["location_id"], r["carried"] = None, target, None
            if "uncertain_place" in self.faults:
                return Outcome("uncertain", {}, {"code": "release_unconfirmed",
                                                 "message": "gripper opened but release not confirmed"},
                               energy_used_pct=energy)
            return Outcome("succeeded", {"object_id": oid, "released": True, "location_id": target},
                           observations=[{"kind": "object_seen", "entity_id": oid, "location_id": target,
                                          "label": o["label"], "attrs": {"placed_by": robot_id}}],
                           energy_used_pct=energy)

        if skill == "map_area":
            # Like the agent: the area_mapped observation rides in the result only, success or not.
            area = params["area_id"]
            self.maps_written += 1
            stem = f"{_safe_name(area, 'area')}-{_safe_name(attempt_id, f'map{self.maps_written}')}"
            partial = "map_incomplete" in self.faults
            ref, coverage = write_synthetic_map(sim_map_root(), self.run_id, stem, partial)
            result = {"area_id": area, "coverage": coverage, "map_ref": ref, "synthetic": True,
                      "observation": {"kind": "area_mapped", "entity_id": f"map:{area}", "area_id": area,
                                      "attrs": {"coverage": coverage, "map_ref": ref}}}
            if coverage < MAP_COVERAGE_TARGET:
                return Outcome("failed", result, {"code": "COVERAGE_INCOMPLETE",
                                                  "message": f"coverage {coverage:.2f} below target "
                                                             f"{MAP_COVERAGE_TARGET:.2f} (synthetic)"},
                               energy_used_pct=energy)
            return Outcome("succeeded", result, energy_used_pct=energy)

        # B7. New skills, new keys only. Positions are synthetic (PLACE_XY), and every result says so.
        if skill == "find_object":
            label, oid = params["label"], params["object_id"]
            seen = [tid for tid, o in sorted(self.objects.items()) if o["label"] == label and o["held_by"] is None]
            if not seen:
                return Outcome("failed", {"object_id": oid, "found": False, "synthetic": True},
                               {"code": "object_not_found", "message": f"no {label} found in the arena (synthetic)"},
                               energy_used_pct=energy)
            tid = seen[0]
            if tid != oid:
                if oid in self.objects:
                    return Outcome("failed", {"object_id": oid, "found": False, "synthetic": True},
                                   {"code": "id_in_use", "message": f"{oid} already names another object (synthetic)"},
                                   energy_used_pct=energy)
                self.objects[oid] = self.objects.pop(tid)  # the truth object takes the Executive's id
            xy = self.object_xy(oid)
            seen_obs = {"kind": "object_seen", "entity_id": oid, "label": label,
                        "location_id": self.objects[oid]["location_id"],
                        "attrs": {"xy_map": xy, "sigma": FIND_SIGMA_M, "sources": [robot_id], "stamp": time.time(),
                                  "synthetic": True}}
            return Outcome("succeeded", {"object_id": oid, "found": True, "xy_map": xy, "synthetic": True},
                           observations=[seen_obs], energy_used_pct=energy)

        if skill == "watch_robot":
            target = params["robot_id"]
            self.watches[target] = robot_id
            return Outcome("succeeded", {"robot_id": target, "tracking": True, "xy_map": self.robot_xy(target),
                                         "synthetic": True}, energy_used_pct=energy)

        if skill == "locate_self":
            watcher = None if robot_id in SELF_LOCALIZING else self.watches.get(robot_id)
            if robot_id not in SELF_LOCALIZING and watcher is None:
                return Outcome("failed", {"located": False, "synthetic": True},
                               {"code": "not_tracked", "message": f"no peer watches {robot_id} (synthetic)"},
                               energy_used_pct=energy)
            return Outcome("succeeded", {"located": True, "xy_map": self.robot_xy(robot_id), "yaw": 0.0,
                                         "sigma": LOCATE_SIGMA_M, "sources": [watcher or robot_id],
                                         "synthetic": True}, energy_used_pct=energy)

        if skill == "observe_object":
            oid, helper = params["object_id"], params["helper_id"]
            o = self.objects.get(oid)
            if o is None or o["held_by"]:
                return Outcome("failed", {"object_id": oid, "synthetic": True},
                               {"code": "object_not_present", "message": f"{oid} not seen (synthetic)"},
                               energy_used_pct=energy)
            xy = self.object_xy(oid)
            seen_obs = {"kind": "object_seen", "entity_id": oid, "label": o["label"], "location_id": o["location_id"],
                        "attrs": {"xy_map": xy, "sigma": OBSERVE_SIGMA_M, "sources": [robot_id, helper],
                                  "stamp": time.time(), "synthetic": True}}
            return Outcome("succeeded", {"object_id": oid, "helper_id": helper, "xy_map": xy,
                                         "helper_xy_map": self.robot_xy(helper), "synthetic": True},
                           observations=[seen_obs], energy_used_pct=energy)

        if skill == "fetch_object":
            oid = params["object_id"]
            o = self.objects.get(oid)
            if o is None or o["held_by"]:
                return Outcome("failed", {"object_id": oid, "held": False, "synthetic": True},
                               {"code": "object_not_present", "message": f"{oid} not where it was seen (synthetic)"},
                               energy_used_pct=energy)
            if o["mass_kg"] > PAYLOAD_LIMIT.get(robot_id, 0.0):
                return Outcome("failed", {"object_id": oid, "held": False, "synthetic": True},
                               {"code": "over_payload", "message": "too heavy"}, energy_used_pct=energy)
            xy = self.object_xy(oid)
            o["held_by"], r["carried"], r["location_id"] = robot_id, oid, o["location_id"]
            return Outcome("succeeded", {"object_id": oid, "held": True, "location_id": r["location_id"],
                                         "xy_map": xy, "synthetic": True}, energy_used_pct=energy)

        return Outcome("failed", {}, {"code": "unsupported_skill", "message": skill})

    def snapshot(self) -> dict[str, Any]:
        """Debug view of hidden truth (never sent to the planner or normal map)."""
        return copy.deepcopy({"world": self.kind, "seed": self.seed, "objects": self.objects,
                              "obstacles": sorted(self.obstacles),
                              "corridor": {r: ("blocked" if r in self.obstacles else "clear") for r in ROUTES},
                              "robots": self.robots, "faults": sorted(self.faults)})


def _next_id(objects: dict[str, Any], label: str) -> str:
    n = 1
    while f"{label}_{n}" in objects:
        n += 1
    return f"{label}_{n}"


def _estimate_ok(params: dict[str, Any]) -> bool:
    """B7: the envelope carries the Executive's object_estimate with a finite [x, y]."""
    est = params.get("object_estimate")
    xy = est.get("xy_map") if isinstance(est, dict) else None
    return (isinstance(xy, list) and len(xy) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in xy))


def _check_seed(seed: Any) -> None:
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
        raise ValueError(f"seed must be a non-negative integer, got {seed!r}")


def world_from_args(args: dict[str, Any]) -> FakeWorld:
    """Build a world from reset arguments (fake gateway and ROS fake fleet share this)."""
    return FakeWorld(list(args.get("faults") or []), seed=args.get("seed"), world=args.get("world") or "fixed",
                     run_id=str(args.get("run_id") or ""))
