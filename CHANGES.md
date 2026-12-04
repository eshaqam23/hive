# Hive: changes on this branch, and what is left

Branch `feature/hive-redesign-and-robot-wiring`, starting from `main` at `9a8652b` ("Updated gripper
topic"). This file records what changed in the front end and the backend, how it was checked, and
what still needs doing before Hive is trusted with real robots.

**The most important caveat first:** everything robot-facing was tested against a mock of the ROS 2
`ros2` CLI, not real ROS 2. ROS 2 was not installed on the development Mac. Run the checklist in
[What to do next](#what-to-do-next) with the real robots before relying on any of it.

---

## Update: merged with `feature/remote_control` (persistent ROS 2 workers)

Branch `feature/redesign-remote-control` combines this branch's front end with the persistent-worker
backend from `feature/remote_control`, which removes the ~1 s discovery delay listed under "Should do"
below. The API, its request and response shapes, and the safety behaviour the front end relies on are
unchanged; only how the backend reaches the robot changed.

- **Backend:** one worker process per robot with a long-lived `rclpy` node, instead of a `ros2` CLI
  call per command. A press reaches the robot in milliseconds; `/cmd_vel` streamed at 20 Hz here (the live-data update below changed it to 10 Hz).
  Connect reads the worker's ROS graph (nodes, topics, `/cmd_vel` subscribers); the deadman and stop
  now run in the worker, which also stops the robot if the backend dies.
- **Ordering:** "newest command wins" is now enforced with command numbers: the page sends `session` and
  `seq` with drive and gripper commands, and the backend rejects an older one with `409` (the front end
  already handles `superseded`). Driving and the gripper are ordered separately.
- **Front end:** unchanged apart from sending `session` and `seq`. `vite.config.js` pins ports 5173 and
  4173 (`strictPort`), because the backend only accepts those origins.
- **Tests:** the mock is now a mock of `rclpy` (`backend/test/mock_ros/python/`) instead of the `ros2`
  CLI, with the same three robots and message log. The suite has 20 checks (added: press latency and
  stream rate, an out-of-order command rejected, drive and gripper ordered independently); 20 of 20 pass.
  Also checked in a browser: connect, hold Forward, hold W, window blur and tab close stop, gripper,
  command log, disconnect, and a `kill -9` of the backend mid-drive (the worker stopped the robot).
- **Requirements:** Node 20.19+ (Vite 7, Tailwind v4); Ubuntu 24.04's `apt` Node 18 is too old.

Sections below describe the original redesign; where they mention `ros2 topic pub`, the worker now
does the equivalent with `rclpy`.

---

## Update: branch `feature/live-data` (live data, reliable multi-car control, Windows launcher)

Design: `docs/superpowers/specs/2026-11-13-hive-live-data-design.md`. Setting up the cars:
`docs/robot-setup.md`.

- **Control:** the drive stream is 10 Hz (not 20), the `/cmd_vel` publisher is reliable with
  `KeepLast(1)`, and a stop is a burst of 5 zero messages over about 200 ms. Stops are confirmed
  against the car's `ros_data` echo, and resent with a red banner if unconfirmed. A power slider
  (20 to 100%, default 50%) scales drive and turn.
- **Live data:** camera, LiDAR and a live topic list in a Live view on each car page, with camera
  quality (Low, Medium, High) and measured MB/s.
- **Isolation:** one ROS domain per car (camera 42, LiDAR 43, gripper 44). The backend pins
  `RMW_IMPLEMENTATION=rmw_fastrtps_cpp` (override with `HIVE_RMW`).
- **Windows:** `npm run hive` from PowerShell starts the backend in WSL and Vite on Windows.
  `npm run backend` starts only the backend (`--backend-only`). `HIVE_WSL_DISTRO` picks the distro.
- **Tests:** Vitest also picks up `scripts/*.test.js`.
- **Change address:** a car's IP address and ROS domain can be changed in place (pencil on its
  Home card, or "Change address" on its car page), for Wi-Fi that hands out a new IP each time. A
  connected car is stopped and disconnected at its old address first, then waits for Connect. The
  old address is let go even when the car shows offline, so no leftover worker keeps a second
  publisher on its `/cmd_vel`.
- **Real-hardware results:** to be added after the checklist in `docs/robot-setup.md` is run.

---

## Update: branch `feature/executive` (mission chat, Executive, Synapse bridge, model router)

Starts from `origin/feature/live-data` (76dc4d4). Build context: `docs/executive-build/CONTEXT.md`.
How to run it: the README's "Executive" section. Choices: `DECISIONS.md`. Live-data's safety
behaviour (hold-to-drive, 10 Hz stream, deadman, stop burst + confirmation, command ordering,
reconnect, stop on disconnect/exit) is unchanged, and all of its tests pass unchanged.

- **Executive:** `origin/exec_v2`'s `backend/hive_exec/` (FastAPI on :8788): planner, validator,
  allocator, scheduler, recovery, edit ops, replan, cancel, fake gateway and fake world. Its
  decision semantics are unchanged. Added: per-task stop (`POST /api/exec/tasks/{task_id}/cancel`,
  through the task-failure recovery path), each dispatched task envelope recorded under
  `runs/<run_id>/agent_commands/<robot>/` and shown as `agent_command` in `/state`,
  `/api/exec/health` per dependency (mission start and approve answer 503 naming what is down),
  and a `/api/exec/map` stub. Fixed: recovery now starts when a sibling task succeeds after
  another task failed.
- **Bridge and fake fleet:** from `origin/exec`: `bridge/` (Synapse bridge on :8790 over
  `@corebrum/core` 0.8.16 + patch v1), `ros/` (`hive_interfaces` with `ExecuteSkill` and
  `FleetControl`, `hive_fake_robots`), `backend/scripts/b_e2e.py`. Hardened for a laptop: the
  fake fleet always runs on domain 77 and Cyclone DDS, the bridge and rosbridge refuse any
  `Origin` header, and the bridge accepts only the three fake robot ids.
- **LLM providers:** a provider store at `~/.hive/providers.yaml` (summer v1 files read as they
  are), roles with ordered fallback chains, a router with failover on transport errors only, a
  probe (models, ping, plan round trip), and `/api/exec/llm` routes. Keys are write-only.
  `QwenPlanner` became `LLMPlanner` over the router; `qwen` stays an accepted alias. Patterns
  ported from `Bhavya007-17/hive@4fa0156`.
- **Launcher:** `npm run hive` starts the car backend, the fake fleet, the bridge, the Executive
  and Vite in that order, each waiting for the previous port, with `[backend] [fleet] [bridge]
  [exec] [vite]` prefixes. One Ctrl+C stops the car backend first. Flags `--no-executive`,
  `--no-bridge`, `--backend-only`; `HIVE_GATEWAY=fake` for the in-process sim.
- **Front end:** tabs Mission | Fleet | Map and a Models page behind the header gear. Mission is
  the chat (thinking, plan card with COMMAND TO AGENT, approve / edit / reject, Stop current,
  replan proposals with a diff, completion card, earlier missions). Fleet is a grid of car panels
  that open the existing car page. Map is a shell on `hive.shared-map.v0` with a DEMO fixture.
  The header has the LIVE dot, a mission pill, the theme toggle and STOP ALL (stops every car and
  cancels the mission). Simulated data is tagged SIM. The old Executive view, plan panel and
  world map were removed.
- **Docs:** `docs/instance-agent-contract.md` (what the real instance agent must implement),
  `docs/shared-map-contract.md` (what the shared map must provide), UI evidence for gates 7–10 in
  `docs/evidence/ui/`.

**How it was checked** (2026-11-19, Windows 11, RTX 5070 Laptop GPU, WSL2 Ubuntu 24.04):

| Check | Result |
| --- | --- |
| `npm test` (Windows Node 24) | 32 files, 297 tests passed |
| live-data pytest (system `python3`) | 152 passed |
| Executive pytest (hive-exec venv) | 244 passed |
| mock e2e (`backend/test/test_e2e.py` against the mock `rclpy`) | 62/62 passed |
| `node bridge/check.mjs` against the fake fleet's rosbridge | 8/8 passed |
| `backend/scripts/b_e2e.py` (Executive through Synapse to the fake fleet) | 9/9 stories passed (`docs/evidence/b-e2e.json`) |
| Browser end to end (Gate 10: Playwright, Chromium, `npm run hive` on the mock car backend) | 10/10 steps passed, including an LLM-planned mission on Groq `openai/gpt-oss-120b` (`docs/evidence/ui/README.md`) |

**Not tested:**

- **No real instance agent.** Every `ExecuteSkill` goal was answered by the fake fleet. The
  contract is written down, but no agent on a car has implemented it.
- **No real shared map.** The Map tab has only been shown empty and with the DEMO fixture;
  `/api/exec/map` is a stub.
- **Executive dispatch was not run on hardware.** No mission has moved a real car. The car
  regression in Gate 10 drove the mock car only, and the cars themselves were last checked on
  `feature/live-data`.
- Ollama and the VT ARC vLLM did not plan a mission during the gates (Ollama was not running at
  Gate 9); only Groq planned live.
  Gemini fails its Test (`Unknown name "seed"`), left unchanged.

---

## Update: branch `feature/agent-integration` (Executive ready for real agents, phase A8)

Starts from `origin/feature/executive` (4d0ae65). The hive-agent fleet (`Bhavya007-17/hive-agent`, its
A9) is the consumer. Choices: `DECISIONS.md` "A8"; rule exceptions: `docs/executive-build/CONTEXT.md` "A8
exceptions"; the agent side: `docs/instance-agent-contract.md`. Live-data's safety behaviour is
unchanged.

- **Bridge clock (core patch v2):** a goal's wait is its envelope `timeout_s` + 30 s, then a targeted
  cancel and uncertain `transport_lost`. `bridge/timeout-check.mjs` proves it, red on the v1 core.
- **Per-skill timeouts:** navigate_to 240, pick_object 300, place_object 120, map_area 480 s.
- **map_area and area_mapped:** lidar_01 maps the arena. The fake fleet writes a small synthetic map
  under `runs/sim_maps/<run_id>/` (coverage 0.95; fault `map_incomplete`), and `/api/exec/map` serves
  the latest map record as `hive.shared-map.v0` with SIM / EMULATED provenance. The chat row reads
  "map saved · NN% coverage".
- **object_held:** "pick up the red block" plans a find stage, then a pick, and no place.
- **Fleet report:** optional `fleet` and per-robot `capabilities` in the FleetControl status reply.
  SIM / EMULATED labels, agent resets (world fixed, no seed; "known" refused), battery unknown, location
  from the agent, capability narrowing.
- **Launcher:** `--agents` (wait for the hive-agent rosbridge, refuse a pre-v2 core, no fake fleet) and
  `--no-open`. README "Executive" says how to build the v2 core and to run it from inside Linux.

**How it was checked** (2026-11-25, laptop, WSL2 Ubuntu 24.04, fake fleet on domain 77, Baseline planner):

| Check | Result |
| --- | --- |
| Executive pytest (hive-exec venv) | 740 passed |
| live-data pytest (system `python3`) | 152 passed |
| `npm test` (WSL Node 22) | 383 of 387 passed; the 4 failures are `scripts/ports.test.js` under WSL mirrored networking, the same 4 as at the A8 baseline. One earlier full run also failed `SettingsPage.test.jsx` once; it passed alone 10/10 three times and in the next full run (flake). |
| mock e2e | 61/62, the same failure as the A8 baseline (mixed topic list, /tf `watch_failed`) |
| `bridge/timeout-check.mjs` | v1-only core: 0/2, goal still running at 15 s. v1+v2 core: 2/2, `transport_lost` at 7.0 s with the fake fleet's attempt canceled |
| `node bridge/check.mjs` / `bridge/origin-check.mjs` (v2 core) | 8/8 / 5/5 |
| `backend/scripts/b_e2e.py` | 12/12 stories (the old 9 + map_area, map_incomplete, object_held; `docs/evidence/b-e2e.json`) |
| Fleet-report and map tests against the test stub | 71 passed |
| UI tests (Executive API client, chat, header, Fleet, Map) | 154 passed (8 files) |
| Headless screenshots | Map tab with the SIM map, Fleet tab with the EMULATED stub (`docs/evidence/ui/README.md` "A8") |

**Not tested:**

- **No hive-agent fleet.** Every goal was answered by the fake fleet; the EMULATED Fleet view came
  from a test stub. hive-agent sends no fleet report yet (its A9 adds it), so narrowing, EMULATED
  labels and agent maps under `HIVE_AGENT_ROOT` have run only against stubs and temp dirs.
- The per-skill timeouts were not checked against real agent run times; hive-agent's A9 gate does that.
- `--agents` was not run on Windows, and not against a real agent fleet.
- No LLM planned an A8 mission (map_area, object_held); prompt v3.5 is checked by tests only.
- Nothing ran on a car or on the desktop (Phase D).

### B7: the Executive plans find -> watch -> locate -> observe -> fetch (branch `feature/autonomy`)

From `origin/feature/agent-integration` (035fbe6). "Find the red box and grab it" becomes six tasks over the
three cars: map_area (lidar_01), find_object (camera_01), watch_robot gripper_01 (lidar_01), locate_self
(gripper_01), observe_object beside gripper_01 (camera_01), fetch_object (gripper_01), each depending on the
one before. The object's map position goes through the Executive's world model, never through the planner.
Choices: `DECISIONS.md` "B7"; agent side: `docs/instance-agent-contract.md` "The autonomy chain (B7)".

- **Catalog:** five new skills (timeouts 300 / 120 / 120 / 240 / 600 s); camera_01 is `rgbd_camera`,
  "visual odometry; located by a peer LiDAR"; gripper_01 is "tracked by a peer LiDAR".
- **World:** `object_seen` with `attrs.xy_map` (+ sigma, sources, stamp) creates or updates the object;
  code fills `object_estimate` into watch_robot / observe_object / fetch_object; a fetch with held true is
  the possession record.
- **Planner:** Baseline template for find / fetch / grab / pick up / secure + an object; prompt v3.6 rule 17
  and one example; the validator accepts the new skills only for robots whose report serves them ready.
- **Fake fleets:** the five skills (new keys only, labelled synthetic) and a capabilities report.
- **UI:** the plan table describes the new skills; the Map tab draws the object (marker, sigma ellipse,
  label) once the world holds its map position.

**How it was checked** (2026-12-03, laptop, WSL2 Ubuntu 24.04, Baseline planner, fake fleet SIM):

| Check | Result |
| --- | --- |
| Executive pytest (hive-exec venv) | 789 passed |
| live-data pytest (system `python3`) | 152 passed |
| `npm test` (WSL Node 22) | 385 of 389 passed; the 4 failures are `scripts/ports.test.js` under WSL mirrored networking, as at A8 |
| mock e2e | 62/62 |
| `backend/scripts/b_e2e.py` over Synapse + ROS fake fleet | 13/13 (the old 12, object_held now the chain, + find_and_grab) |
| Browser mission over Synapse + ROS fake fleet | "Find the red box and grab it": 6 tasks, completed in 17 s, red_block_1 at (2.8, 1.8) held by gripper_01, marker on the Map tab (`docs/evidence/ui/README.md` "B7") |

**Not tested:** no hive-agent fleet serves the five skills yet (its B8); no LLM planned a B7 mission
(prompt v3.6 is checked by tests only); the timeouts are not yet checked against agent run times; nothing
ran on a car.

### H1: integration release for the desktop

No behaviour change. hive-agent pins this branch and runs it on the desktop against the real cars.

- **Merged `origin/feature/executive`** for 959223b ("pin the fake fleet's Cyclone DDS to
  loopback"), which A8 branched before. Without it, under WSL mirrored networking the fake fleet's
  nodes never discover each other ("/hive/fleet_control does not exist"), and hive-agent's
  `hive_baseline.sh`, the bridge checks and `b_e2e` all start that fake fleet.
- **`docs/robot-setup.md` "A second machine (the agent desktop)":** `ROS_STATIC_PEERS` lists every
  machine that drives a car, one `ufw` rule per machine, the Hyper-V rule on a Windows + WSL2
  desktop, reserve its IP. The Hive app and a hive-agent fleet never drive the same car: a connected
  car is a second `/cmd_vel` publisher, so the agent's cmd guard publishes nothing and the agent
  rejects every goal `manual_override` until the car is disconnected.
- **README "Running against hive-agent":** viewing from another machine through an SSH tunnel for
  5173, 8787 and 8788, with the `127.0.0.1` binding unchanged.

---

## Summary

| Area | State |
| --- | --- |
| Front end look | Rebuilt: the Claude app's design (dark mode), with a few Spotify touches |
| 3D models | Real ROS / Gazebo CAD, shown in an RViz-style viewer you can orbit, pan and zoom |
| Backend | Rewritten for real robots: safe stop ordering, hold-to-drive, deadman, real connect checks |
| Front end ↔ backend wiring | Rewired to the new backend, tested end to end in a browser against the mock |
| Tests | `backend/test/`: mock `ros2` CLI, three simulated robots, a 16-check end-to-end suite |
| Real robots | **Not yet tested** |
| Phone layout | Not worked on, by request |

---

## Backend (`backend/server.py`)

### Bugs fixed

Measured against the original code with the end-to-end suite: **4 of 16 checks passed before, 16 of
16 after.**

1. **A stop could arrive before the drive command it was meant to stop.** Each press started its own
   `ros2 topic pub`, and each takes about a second to discover the robot. With realistic discovery
   delays, Forward then Stop left the robot driving forward in 4 of 6 trials. Each robot now has one
   command channel per topic group; a new command kills any older process still in flight, so the
   newest command always wins (6 of 6 correct afterwards).
2. **Connect reported Live for a robot that was switched off.** `ros2 node list` exits 0 even when it
   finds nothing. Connect now requires at least one node to answer.
3. **Any website open in the browser could drive the robot.** The API answered every origin with
   `Access-Control-Allow-Origin: *`. Only Hive's own origins are allowed now (`HIVE_ALLOWED_ORIGINS`);
   others get 403.
4. **Driving a robot whose driver was not running hung for 8 seconds,** then said "ROS command timed
   out." `--once -w 1` without `--max-wait-time-secs` waits forever. It now fails in about 4 seconds
   with "Nothing on the robot is listening on /cmd_vel".
5. **A non-object JSON body crashed with a 500.** Bodies are now validated (object, valid JSON, 64 KB
   limit) and return 400 or 413.
6. **Connect used the `ros2` daemon,** which can remember an old peer list. Discovery now runs with
   `--no-daemon --spin-time 2.5`.
7. **Commands ran in a login shell** (`bash -lc`), so the operator's own profile could change the ROS
   environment. Now `bash -c`.
8. **Shutting the backend down left robots running.** Ctrl+C / SIGTERM now stops every robot it was
   driving, then exits.

### Added

- **Hold-to-drive streaming:** `POST /api/robots/drive` streams `/cmd_vel` at 10 Hz
  (`ros2 topic pub -r 10 -w 1 --max-wait-time-secs 4`) until stop.
- **Deadman:** `POST /api/robots/drive/keepalive` every 250 ms while driving; if keepalives stop for
  1 s, the backend stops the robot itself.
- **Real connect:** `ros2 node list`, `topic list -t` and `topic info /cmd_vel` run in parallel;
  returns nodes, topics and the `/cmd_vel` subscriber count, and warns if nothing listens.
- **Status:** `POST /api/robots/status`, used every 20 s to notice a robot that went quiet.
- **Command log delivery:** `POST /api/robots/command` publishes the text as `std_msgs/msg/String` on
  `/hive/command` (`HIVE_COMMAND_TOPIC`). Text is JSON-escaped and shell-quoted; quotes, `$` and
  backticks arrive intact.
- **Disconnect:** `POST /api/robots/disconnect` stops the robot before letting it go.
- **Health:** `GET /api/health` reports whether the ROS 2 setup script exists.
- **Clear errors:** ROS 2 missing (503), robot not answering or nothing listening (502), replaced by
  a newer command (409), timeout (504).

The original `POST /api/robots/control` (one-shot actions and the gripper) still works.

---

## Front end (`src/`)

### Design

- **Claude app layout:** a flat sidebar with an "Add robot" row in place of Claude's "New chat", Home
  and Command log, the Robots list (All / Live / Offline filters), and a backend status footer.
  Claude's dark palette (`#262624`), Newsreader serif for headings and Hive's replies, coral as the
  one accent.
- **Spotify touches:** a play button that appears on card hover (connect / disconnect), signal bars
  for live robots, a floating drive dock on Home.
- **Kept as approved:** the hexagon logo, the hero with its buttons and stats (description shortened
  to one line), the coral command-log callout, the drive controls beside topics and capabilities,
  and the Robots list with its filters.
- **Tailwind CSS v4** added (`vite.config.js`, `src/styles.css`). three.js is split into its own chunk.
- Design tokens and copy came from the design-taste-frontend skill (copy linted: 0 fail, 0 warn);
  reviewed against Vercel's web interface guidelines.

### 3D models

- **Real CAD, not stylised models:** the NXP MR-Buggy3 Gazebo model (Rudis Laboratories, CC BY 4.0)
  as the car, with real payloads: an Intel RealSense D435 (camera car), a TurtleBot3 LDS-01 lidar
  (LiDAR car), and an OpenMANIPULATOR-X arm (gripper car), all Apache 2.0.
- Converted from ~110 MB of Collada / STL to ~713 KB of meshopt-compressed GLB in `public/models/`,
  stored in ROS coordinates (x forward, y left, z up). Licences and changes are recorded in
  `public/models/CREDITS.md`, with the Apache 2.0 text alongside.
- **RViz-style viewer** (`src/RobotViewer.jsx`) on each robot's page: left-drag orbit, right-drag pan,
  scroll zoom, front / side / top views, zoom buttons, a 10 cm grid and a ROS axis triad (x red,
  y green, z blue). Renders only while moving.
- Cards, preset cards, sidebar thumbnails, the dock and the Add dialog show snapshots of the same
  models, drawn by one shared offscreen renderer (one WebGL context for the whole page).

### Wiring to the backend (bugs fixed)

1. **Driving is hold-to-drive:** pointer down / up on the pad and dock buttons, Space or Enter held on
   a focused button, or holding W A S D / arrows. Keepalive every 250 ms while held.
2. **Stops on anything that takes your hands off the controls:** release, Stop or Space, the window
   losing focus, the tab being hidden, or the page closing (a `sendBeacon` stop).
3. **Connect shows what it found:** "Found N nodes and M topics on domain D", and an amber warning if
   nothing listens on `/cmd_vel`.
4. **Disconnect stops the robot** instead of only changing the label.
5. **Lost contact:** connected robots are checked every 20 s and marked "Lost contact" if they stop
   answering.
6. **The command log really sends:** to each connected robot, with a delivered / not delivered line
   per robot. It used to show "executing" without sending anything.
7. **A reload no longer shows robots as Live** without checking; every robot starts disconnected.
8. **ROS domains are never silently reassigned.** Loading only repairs invalid IDs; the Add dialog
   refuses a domain another robot already uses, and says which robot has it.
9. **Clear errors** when the backend is not running ("Can't reach the Hive backend … npm run backend")
   or ROS 2 is missing (shown in the sidebar footer).
10. IP format checked in the Add dialog; `setPointerCapture` failures can no longer block a press.

---

## How it was checked

- **Backend:** `backend/test/test_e2e.py` against the mock in `backend/test/mock_ros/`, which scopes
  discovery by `ROS_DOMAIN_ID` and `ROS_STATIC_PEERS` and records every message each simulated robot
  receives. 16 of 16 pass. The stop-ordering race was also run with randomised discovery delay.
- **Front end:** driven in a browser against the same mock: connect (running, powered off, no driver),
  holding Forward by pointer, holding W, losing focus mid-drive, the command log, disconnect, a robot
  dropping off mid-session, and a duplicate domain. Each was checked against what the simulated robot
  received, not only what the page showed. No JavaScript errors on a fresh load.
- **Builds:** `npm run build` passes.

Re-run the backend tests:

```bash
HIVE_ROS_SETUP="$PWD/backend/test/mock_ros/setup.bash" python3 backend/server.py
```

```bash
python3 backend/test/test_e2e.py backend/test/mock_ros
```

---

## What to do next

### Must do before trusting it with robots

- [ ] **Test with real ROS 2 and a real robot,** wheels off the ground, using "First run with the real
      robots" in `README.md`: connect, hold Forward and release, hold W and click away, close the tab
      mid-drive (deadman), disconnect.
- [ ] **Check DDS discovery on the real network.** The laptop uses `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`
      plus `ROS_STATIC_PEERS=<robot IP>`; confirm each robot can discover the laptop back (default
      `SUBNET` discovery, or `ROS_STATIC_PEERS=<laptop IP>` on the robot).
- [ ] **Confirm each robot runs a driver on `/cmd_vel`** and is on the domain entered in Hive.
- [ ] **Add a `/cmd_vel` timeout on the robot side.** Releasing a control stops the stream at once,
      but the zero Twist takes about a second to arrive (each `ros2` call rediscovers the robot).

### Should do

- [ ] **Persistent ROS bridge per robot** (an `rclpy` node kept alive by the backend) to remove the
      ~1 s discovery delay on every command. This would make stops near-instant and driving feel
      responsive. Not built yet because it could not be tested without ROS 2.
- [ ] **A node on the robot that acts on `/hive/command`.** Hive now delivers the text; nothing on the
      robot interprets it yet.
- [ ] **Tune the payload mounts** in `src/robotModels.js`: the RealSense on the camera car may sit
      inside the top deck, and the lidar needs checking the same way.
- [ ] **The gripper arm** shows in flat grey and is oversized in its straight-out pose; fold it and
      give it its real dark colours.
- [ ] **Make the models larger in their cards.**
- [ ] **Check the viewer controls by hand** in a desktop browser with motion allowed (orbit, pan,
      zoom, view buttons). The test browser forced reduced motion and could not drag.

### Could do

- [ ] Real camera and lidar topic viewers (the Topics list shows names and types only).
- [ ] Speed control instead of the fixed `±0.5` linear and `±1.0` angular.
- [ ] Authentication if the backend is ever exposed beyond `127.0.0.1` (the origin check only protects
      a backend bound to localhost).
- [ ] Phone layout (skipped by request).
- [ ] Remove `public/models/` meshes you do not use, if a preset is dropped.

---

## Files changed

| File | Change |
| --- | --- |
| `backend/server.py` | Rewritten (see Backend) |
| `backend/test/` | New: mock `ros2` CLI, simulated robots, end-to-end suite, README |
| `src/App.jsx` | Rebuilt UI and backend wiring |
| `src/RobotViewer.jsx` | New: RViz-style 3D viewer |
| `src/robotModels.js` | New: model loading, preset assembly, snapshots |
| `src/styles.css` | Rewritten for Tailwind v4 and the Claude design tokens |
| `public/models/` | New: CAD models (GLB), credits, Apache 2.0 licence |
| `index.html` | Fonts, title, description, theme colour |
| `vite.config.js` | New: React and Tailwind plugins, three.js chunk |
| `package.json`, `package-lock.json` | Added `three`, `tailwindcss`, `@tailwindcss/vite` |
| `README.md` | How Hive talks to robots, safety, robot requirements, configuration, API, first-run checklist |
| `.gitignore` | Ignores the mock's runtime logs |
| `CHANGES.md` | This file |
