"""Static capability catalog and named-location world fixture.

All durations, energy costs and limits are SYNTHETIC fixture values for the fake
fleet. Navigation/localization are simulation assumptions. Required capabilities
for a task are derived from this catalog, never from model claims.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

SYNTHETIC_NOTE = "synthetic fixture values (fake fleet); not measured on hardware"


@dataclass(frozen=True)
class SkillDef:
    kind: str
    signature: str
    description: str
    duration_s: float  # synthetic
    energy_pct: float  # synthetic
    effect_commit: str  # when the effect is considered committed
    # Sent as the envelope timeout_s (<= 600). It must cover the slowest real agent run of the skill;
    # the bridge waits timeout_s + HIVE_BRIDGE_TIMEOUT_MARGIN_S for the result (A8, DECISIONS.md).
    timeout_s: float = 60.0


SKILLS: dict[str, SkillDef] = {
    s.kind: s
    for s in [
        SkillDef("navigate_to", "navigate_to(location_id, route_id|null)",
                 "Drive to a named location. Moving between pickup_zone and dropoff_zone requires "
                 "route_id=pickup_corridor and a fresh observation that the corridor is clear.",
                 4.0, 3.0, "robot reports arrival at location_id", timeout_s=240.0),
        SkillDef("inspect_area", "inspect_area(area_id, object_query)",
                 "Camera looks for objects matching a label in an area it can observe. "
                 "May succeed with nothing found.",
                 3.0, 1.0, "observation report accepted"),
        SkillDef("capture_image", "capture_image(area_id)",
                 "Camera captures an image of an observable area.",
                 2.0, 0.5, "image report accepted"),
        SkillDef("scan_route", "scan_route(route_id)",
                 "Lidar scans a route it can observe and reports clear or blocked. "
                 "May succeed with a blocked result.",
                 3.0, 1.0, "scan report accepted"),
        SkillDef("pick_object", "pick_object(object_id)",
                 "Gripper picks a uniquely observed object at its current location.",
                 3.0, 2.0, "gripper confirms object held", timeout_s=300.0),
        SkillDef("place_object", "place_object(object_id, location_id)",
                 "Gripper releases the held object at its current location (= location_id).",
                 2.0, 1.0, "gripper confirms release at location_id", timeout_s=120.0),
        # A8: 480 s = the agent's 300 s exploration budget + 60 s navigation + path check, map save
        # and margin (DECISIONS.md). The effect is a map record, never a robot location change.
        SkillDef("map_area", "map_area(area_id)",
                 "Lidar explores an area it can map and saves an occupancy map; reports coverage. "
                 "May fail with a partial map (coverage below target).",
                 6.0, 4.0, "robot reports a saved map with coverage >= target", timeout_s=480.0),
        # B7: the autonomy skills. The planner names objects by id only; the Executive fills what the robot needs
        # (the find's label and object id, the object's latest map estimate) into the envelope params. Each
        # timeout_s must cover the agent's elapsed bound for the skill (B8 checks it; DECISIONS.md B7).
        SkillDef("find_object", "find_object(query)",
                 "Camera car searches the arena for query (the operator's words) and reports the object's map "
                 "position; it is named <label>_1.",
                 8.0, 3.0, "robot reports the object seen with a map position", timeout_s=300.0),
        SkillDef("watch_robot", "watch_robot(robot_id, object_id)",
                 "LiDAR car tracks robot_id near the object so that robot can locate itself.",
                 3.0, 1.0, "robot reports the watched robot tracked", timeout_s=120.0),
        SkillDef("locate_self", "locate_self()",
                 "Robot finds its own map pose (own sensors or a watching peer).",
                 2.0, 0.5, "robot reports its map pose", timeout_s=120.0),
        SkillDef("observe_object", "observe_object(object_id, helper_id)",
                 "Camera car sees the object beside the helper and refreshes its map position.",
                 4.0, 1.0, "robot reports the object seen with a fresh map position", timeout_s=240.0),
        SkillDef("fetch_object", "fetch_object(object_id)",
                 "Gripper drives to the object's latest map position, grabs it and keeps holding it.",
                 6.0, 3.0, "gripper confirms object held", timeout_s=600.0),
    ]
}

# B7: skills a robot runs only when its fleet report serves them ready (fleet_report.report_ineligibility).
AUTONOMY_SKILLS = frozenset({"find_object", "watch_robot", "locate_self", "observe_object", "fetch_object"})


@dataclass(frozen=True)
class RobotDescriptor:
    robot_id: str
    display_name: str
    preset: str  # maps to frontend PRESET_ROBOTS key
    skills: tuple[str, ...]
    start_location: str
    reachable_locations: tuple[str, ...]
    observable_areas: tuple[str, ...] = ()
    observable_routes: tuple[str, ...] = ()
    map_areas: tuple[str, ...] = ()  # A8: areas the robot can map with map_area
    payload_limit_kg: float = 0.0
    capacity: int = 0
    ros_action: str = ""  # Delivery B adapter routing
    notes: str = ""
    sensors: tuple[str, ...] = ()  # synthetic: what the robot senses with, empty = nothing onboard
    localization: str = ""  # synthetic: how the robot knows where it is / how it gets to a target

    def as_dict(self) -> dict:
        return {
            "robot_id": self.robot_id,
            "display_name": self.display_name,
            "preset": self.preset,
            "skills": list(self.skills),
            "start_location": self.start_location,
            "reachable_locations": list(self.reachable_locations),
            "observable_areas": list(self.observable_areas),
            "observable_routes": list(self.observable_routes),
            "map_areas": list(self.map_areas),
            "payload_limit_kg": self.payload_limit_kg,
            "capacity": self.capacity,
            "adapter": {"fake": self.robot_id, "ros_action": self.ros_action},
            "notes": self.notes,
            "sensors": list(self.sensors),
            "localization": self.localization,
        }


ROBOTS: dict[str, RobotDescriptor] = {
    r.robot_id: r
    for r in [
        RobotDescriptor(
            "camera_01", "Camera RC Car", "cameraRcCar",
            ("inspect_area", "capture_image", "navigate_to", "find_object", "observe_object", "locate_self"),
            start_location="camera_post", reachable_locations=("camera_post",),
            observable_areas=("work_area", "pickup_zone"),
            ros_action="/camera_01/execute_skill",
            notes="Identifies trusted object profiles; does not measure mass from pixels.",
            sensors=("rgbd_camera",),
            localization="visual odometry; located by a peer LiDAR",
        ),
        RobotDescriptor(
            "lidar_01", "LiDAR RC Car", "lidarRcCar",
            ("scan_route", "navigate_to", "map_area", "watch_robot"),
            start_location="lidar_post", reachable_locations=("lidar_post",),
            observable_routes=("pickup_corridor",), map_areas=("arena",),
            ros_action="/lidar_01/execute_skill",
            sensors=("2d_lidar",),
            localization="fixed at lidar_post (synthetic)",
        ),
        RobotDescriptor(
            "gripper_01", "Gripper RC Car", "gripperRcCar",
            ("pick_object", "place_object", "navigate_to", "locate_self", "fetch_object"),
            start_location="dropoff_zone", reachable_locations=("dropoff_zone", "pickup_zone"),
            payload_limit_kg=0.25, capacity=1,
            ros_action="/gripper_01/execute_skill",
            sensors=(),
            localization="tracked by a peer LiDAR",
        ),
    ]
}


@dataclass(frozen=True)
class Location:
    location_id: str
    label: str
    kind: str  # post | zone | area
    x: float  # schematic map coordinates for the UI only
    y: float
    within: Optional[str] = None


LOCATIONS: dict[str, Location] = {
    loc.location_id: loc
    for loc in [
        Location("work_area", "Work area", "area", 70, 30),
        Location("pickup_zone", "Pickup zone", "zone", 72, 34, within="work_area"),
        Location("dropoff_zone", "Drop-off zone", "zone", 15, 70),
        Location("camera_post", "Camera post", "post", 80, 10),
        Location("lidar_post", "LiDAR post", "post", 40, 82),
    ]
}

AREAS = ("work_area", "pickup_zone", "dropoff_zone")
MAP_AREAS = ("arena",)  # A8: the whole arena, mapped by map_area (contracts.MapAreaId)


@dataclass(frozen=True)
class Route:
    route_id: str
    a: str
    b: str
    bidirectional: bool = True


ROUTES: dict[str, Route] = {"pickup_corridor": Route("pickup_corridor", "dropoff_zone", "pickup_zone")}


@dataclass(frozen=True)
class ObjectProfile:
    label: str
    mass_kg: float
    description: str
    aliases: tuple[str, ...] = ()
    synthetic: bool = True  # every mass below is a synthetic fixture value (SYNTHETIC_NOTE)


# Object labels are open vocabulary (lowercase snake_case). A profile makes an object
# carriable: its mass comes from the profile, never from perception. Labels without a
# profile can be found and photographed but not picked up.
LABEL_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"

OBJECT_PROFILES: dict[str, ObjectProfile] = {p.label: p for p in (
    ObjectProfile("red_block", 0.10, "small red foam block (compatible profile)", ("red_box", "red_cube", "red_brick")),
    ObjectProfile("blue_block", 0.10, "small blue foam block", ("blue_box", "blue_cube", "blue_brick")),
    ObjectProfile("green_block", 0.10, "small green foam block", ("green_box", "green_cube", "green_brick")),
    ObjectProfile("duck", 0.05, "rubber toy duck", ("rubber_duck", "toy_duck", "rubber_ducky")),
    ObjectProfile("tennis_ball", 0.06, "tennis ball", ("tennisball", "yellow_ball")),
    ObjectProfile("traffic_cone", 0.20, "small orange traffic cone", ("cone", "safety_cone", "orange_cone")),
    ObjectProfile("rc_car", 1.20, "remote-control toy car (over the gripper payload)",
                  ("toy_car", "rc_truck", "rc_vehicle", "remote_control_car")),
    ObjectProfile("cardboard_box", 0.40, "small cardboard box", ("carton", "shipping_box")),
    ObjectProfile("water_bottle", 0.50, "full plastic water bottle", ("bottle", "plastic_bottle")),
)}

LABEL_ALIASES: dict[str, str] = {a: p.label for p in OBJECT_PROFILES.values() for a in p.aliases}


def canonical_label(label: str) -> str:
    """Deterministic label normalisation: case/space/hyphen folding, then the alias map.

    Unknown labels pass through (normalised) so open-vocabulary objects keep their name.
    """
    norm = re.sub(r"[\s\-]+", "_", label.strip().lower())
    return LABEL_ALIASES.get(norm, norm)


def profile_for(label: Optional[str]) -> Optional[ObjectProfile]:
    return OBJECT_PROFILES.get(canonical_label(label)) if label else None


def normalize_phrase(text: str) -> str:
    """B7: an object phrase as find_object carries it: lowercase words split by single spaces ("Red-box" -> "red box")."""
    return " ".join(re.sub(r"[_\-]+", " ", text.lower()).split())


def phrase_label(phrase: str) -> str:
    """B7: the object label a find_object query gives its object: the phrase as a canonical label (red box -> red_block)."""
    return canonical_label(normalize_phrase(phrase))


def found_object_id(phrase: str) -> str:
    """B7: the object id a find_object query names: <label>_1. The Executive sends it in the envelope and the robot
    reports what it finds under it, so the planner can name the object before it is found."""
    return f"{phrase_label(phrase)}_1"

BATTERY_START_PCT = 80.0
BATTERY_RESERVE_PCT = 20.0
OBSERVATION_FRESH_S = 600.0  # synthetic freshness window


def route_between(a: str, b: str) -> Optional[Route]:
    for route in ROUTES.values():
        if (route.a == a and route.b == b) or (route.bidirectional and route.a == b and route.b == a):
            return route
    return None


def area_contains(area_id: str, location_id: Optional[str]) -> bool:
    if location_id is None:
        return False
    if area_id == location_id:
        return True
    loc = LOCATIONS.get(location_id)
    return bool(loc and loc.within == area_id)


def catalog_dict() -> dict:
    return {
        "note": SYNTHETIC_NOTE,
        "skills": {k: vars(v) for k, v in SKILLS.items()},
        "robots": [r.as_dict() for r in ROBOTS.values()],
        "locations": [vars(l) for l in LOCATIONS.values()],
        "routes": [vars(r) for r in ROUTES.values()],
        "object_profiles": {k: vars(v) for k, v in OBJECT_PROFILES.items()},
        "battery": {"start_pct": BATTERY_START_PCT, "reserve_pct": BATTERY_RESERVE_PCT},
    }
