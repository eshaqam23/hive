# Hive

Hive is an early prototype for controlling and monitoring a ROS 2 robot fleet from one operator laptop.

The current version has a React front end and a small Python backend. The first real control goal is manual remote control of preset ROS 2 RC car robots over the local network.

## Current Features

- Fleet dashboard with locally saved robots
- Add Robot modal for creating local robot profiles
- Preset robot types:
  - Camera RC Car
  - LiDAR RC Car
  - Gripper RC Car
- Robot profile pages with capabilities, ROS 2 topic lists, and manual control buttons
- Per-robot ROS domain IDs so robots can reuse topic names without colliding
- ROS 2 `/cmd_vel` publish commands for forward, backward, left rotation, right rotation, and stop
- Gripper open/close buttons for the Gripper RC Car preset
- Command log that sends text to each connected robot on `/hive/command`
- Hold-to-drive with keyboard (W A S D / arrows, Space to stop) and a backend deadman
- Live data from each car, in a Live view next to the 3D model: camera image, LiDAR scan plot, and a topic list. A car page streams only what is on screen: the topic in the Live view, `/ros_data` and `/esp_data`, and the rows you switch on with **watch** (any other row shows its name and type only, so opening a page never pulls every topic over Wi-Fi). Click a row to open it in the Live view.
- Power slider (20 to 100%, default 50%) that scales driving and turning together
- Stop confirmation: after a stop Hive checks the car's own `ros_data` echo and shows a red banner if the car may still be moving
- Camera quality picker (Low, Medium, High) and the measured MB/s coming from the car, so three cars can share campus Wi-Fi
- RViz-style 3D viewer of each robot's CAD model (orbit, pan, zoom, grid, axes)
- Local persistence with `localStorage`

## Tech Stack

- JavaScript
- React
- Vite
- CSS
- Python standard library backend
- ROS 2 Jazzy `rclpy` (one long-lived node per robot)

## Requirements

- Ubuntu 24.04, or Windows 11 with WSL2 (Ubuntu 24.04, mirrored networking)
- ROS 2 Jazzy installed at `/opt/ros/jazzy` (inside WSL on Windows)
- Node.js 20.19 or newer, and npm (on Windows, install Node on Windows, not in WSL)
- Python 3 (in WSL on Windows)

Vite 7 and Tailwind CSS v4 need Node 20 or newer, so the Node 18 that Ubuntu 24.04's `apt` installs
is too old. Install Node 22 from [NodeSource](https://github.com/nodesource/distributions) or with
[nvm](https://github.com/nvm-sh/nvm). This project was built and tested with Node `v24.18.0` and npm `11.16.0`.

## Install

```bash
npm install
```

## Run

Start the app with:

```bash
npm run hive
```

This starts, in order, and waits for each one's port before starting the next:

1. `[backend]` the car backend, `python3 backend/server.py` on :8787
2. `[fleet]` the fake fleet, `bash ros/run_fake_fleet.sh` (three fake robots + rosbridge on :9090, `ROS_DOMAIN_ID=77`)
3. `[bridge]` the bridge, `node bridge/server.mjs` on :8790
4. `[exec]` the Executive, `$HIVE_EXEC_PYTHON -m hive_exec` in `backend/` on :8788 (default `~/.venvs/hive-exec/bin/python`)
5. `[vite]` the front end on :5173, which then opens in the browser

Each line of output carries its process's prefix. The fake fleet and the bridge only start with
`HIVE_GATEWAY=synapse`, the default. With `HIVE_GATEWAY=fake` the Executive runs its in-process
simulation instead and needs no ROS. Both fleets are simulated, and the UI labels their data SIM.

One Ctrl+C stops everything: the car backend first (it stops every robot it is driving), then the
Executive, the bridge, the fake fleet and Vite. If a port is already taken, the launcher refuses
to start and names the leftover process and the `pkill` that stops it.

| Flag | Effect |
| --- | --- |
| `--no-executive` | car backend + Vite only (no Executive, bridge or fake fleet) |
| `--no-bridge` | no bridge or fake fleet; the Executive uses `HIVE_GATEWAY` as set (bring your own bridge on :8790 for `synapse`) |
| `--backend-only` | the car backend alone (`npm run backend`) |
| `--agents` | no fake fleet: the bridge and Executive run against the hive-agent fleet's rosbridge on :9090 (see [Running against hive-agent](#running-against-hive-agent---agents)) |
| `--no-open` | do not open a browser (Vite without `--open`; WSL has none) |

Pass flags after `--`, for example `npm run hive -- --no-executive`.

- **Ubuntu:** run it in a terminal. The backend is `python3 backend/server.py` (set `HIVE_PYTHON` to use another Python).
- **Windows:** run it from PowerShell. `rclpy` only exists in WSL, so the launcher starts the backend, the fake fleet, the bridge and the Executive inside WSL (`wsl.exe --cd <repo> --exec ...`) and Vite on Windows. With mirrored networking the Windows browser reaches them on `127.0.0.1`. Set `HIVE_WSL_DISTRO` to pick a distro other than the WSL default. The bridge uses WSL's Node (it loads `~/.nvm/nvm.sh` if present). Ctrl+C in PowerShell makes the launcher send each process SIGINT inside WSL, so the backend stops every robot before exiting, as on Ubuntu. `HIVE_GATEWAY`, `HIVE_PROVIDERS_FILE`, `HIVE_SIM_TIME_SCALE` and `HIVE_EXEC_PYTHON` reach WSL through `WSLENV` when they are set.

You can also run the pieces separately (`npm run backend` is the same launcher with `--backend-only`, so it also uses WSL on Windows):

```bash
npm run backend
npm run frontend
```

To reach real cars you also need each Pi's domain and firewall set up, and on Windows a Hyper-V
firewall rule for WSL. See [docs/robot-setup.md](docs/robot-setup.md).

If you want to launch the app by typing `hive`, link the local package once:

```bash
npm link
```

Then start it with:

```bash
hive
```

## Executive

The Executive turns a typed mission into a plan: tasks, the car each task goes to, and the exact
command that car's instance agent will receive. Nothing moves until you approve. Approved tasks go
out over the AgenticROS / Synapse bridge as ROS 2 `ExecuteSkill` actions. The fake fleet answers
them, or, with `--agents`, the hive-agent fleet (the instance agents) behind the same action names
([docs/instance-agent-contract.md](docs/instance-agent-contract.md)).

### Tabs

- **Mission** (opens first; the HIVE mark also opens it): a chat column. Type a mission ("Describe
  a mission", Enter sends, Shift+Enter adds a line). You get the Executive's thinking, then a plan
  card (TASK · WHAT · SENT TO · COMMAND TO AGENT · STATUS) with Approve & run, Edit plan and
  Reject. While a mission runs, rows tick through accepted / in progress / done / failed; each
  running row has Stop current, a failure produces a Replan proposal (Approve rev N · Edit · Keep
  rev N-1), and the mission ends in a completion card. A planner chip picks the LLM planner or
  Baseline (no LLM). Earlier missions are listed above the thread.
- **Fleet:** one panel per car with its link state and Executive status. Clicking a panel opens
  the existing car page (Live view, hold-to-drive, Activity). The command log lives here.
- **Map:** the shared map on the `hive.shared-map.v0` contract
  ([docs/shared-map-contract.md](docs/shared-map-contract.md)): the latest map a succeeded
  `map_area` saved, from `GET /api/exec/map`, tagged SIM or EMULATED like the fleet. Until there is
  one it says "Shared perception map not built yet" with the Executive's reason; the DEMO toggle
  shows a fixture, watermarked DEMO.
- **Models** (gear in the header): roles on top (Executive: plans missions; Instance agent: not
  built yet), each bound to a provider, a model and an ordered fallback chain. Provider cards
  below with Test, Edit and Delete. Add provider starts from a template.

The header also has the LIVE dot, a mission pill (`mission running · rev N · mm:ss`), the theme
toggle and **STOP ALL**, which stops every connected car through the car backend and cancels the
Executive mission. Anything that comes from the fake world or fake fleet (location, battery,
availability, maps) carries a **SIM** tag. An agent fleet whose fleet report gives its evidence as
emulated carries **EMULATED**; only an agent fleet that reports real evidence carries neither. A
battery an agent fleet does not report reads "battery unknown".

### Models setup

Providers and role bindings are stored in `~/.hive/providers.yaml` (mode 0600, outside the repo,
gitignored anywhere in the tree; `HIVE_PROVIDERS_FILE` points elsewhere). Edit them on the Models
page. Keys are write-only: after saving, the page shows only whether a key is present and its last
four characters. A save applies to the next mission.

- **Ollama (local):** install Ollama on Windows or in WSL and pull the model: `ollama pull
  qwen3:8b`. With WSL mirrored networking, Ollama on Windows is reached from WSL at
  `http://127.0.0.1:11434`. Structured mode `ollama_format`, no key.
- **VT ARC (vLLM):** vLLM runs on an ARC compute node. Open the tunnel yourself in another
  terminal and leave it open; Hive never runs ssh:
  ```bash
  ssh -L 8000:<compute-node>:8000 <pid>@tinkercliffs1.arc.vt.edu
  ```
  The base URL stays `http://127.0.0.1:8000/v1`. Use `guided_json` instead of `structured_outputs`
  for vLLM older than 0.10. A key is needed only if the server was started with `--api-key`.
- **Hosted OSS-model providers:** presets for Groq, Cerebras, OpenRouter, Together AI and Google
  Gemini (OpenAI endpoint), or Other. Paste the provider's key into the card; it goes only into the
  store file. Structured mode `json_schema`. Gemini currently fails Test with `Unknown name "seed"`
  because the hosted presets send a seed.
- **Local OpenAI-compatible server:** LM Studio (`:1234/v1`), llama.cpp server (`:8080/v1`) or a
  local vLLM (`:8000/v1`). Use `json_object` if the server rejects `json_schema`.

Press **Test** on a card before a mission: it lists models, sends a ping, then does one plan
round trip (10 s per request, no retries). The planner chip says "live" only for the row the last
Test proved. While no store file exists, `QWEN_*` variables (see `.env.example`) become a read-only
`env` row; the first save creates the store and `QWEN_*` is no longer read.

### Running it

`npm run hive` (see [Run](#run)) starts the Executive with the rest. Modes:

| Command | What runs |
| --- | --- |
| `npm run hive` | car backend, fake fleet, bridge, Executive (`HIVE_GATEWAY=synapse`, the default), Vite |
| `HIVE_GATEWAY=fake npm run hive` | car backend, Executive with its in-process simulation (no ROS, no bridge), Vite |
| `npm run hive -- --no-bridge` | no fake fleet or bridge; the Executive uses `HIVE_GATEWAY` as set (bring your own bridge on :8790 for `synapse`) |
| `npm run hive -- --no-executive` | car backend + Vite only |
| `npm run hive -- --agents --no-open` | car backend, bridge, Executive and Vite against the hive-agent fleet (no fake fleet); from inside Linux |
| `npm run backend` | the car backend alone (`--backend-only`) |
| `HIVE_ROS_SETUP=$PWD/backend/test/mock_ros/setup.bash npm run hive` | everything above with the car backend on the mock `rclpy` (three simulated cars) |

In PowerShell, set the variables first (`$env:HIVE_GATEWAY = "fake"`). `HIVE_GATEWAY`,
`HIVE_PROVIDERS_FILE`, `HIVE_SIM_TIME_SCALE`, `HIVE_EXEC_PYTHON`, `HIVE_ROS_SETUP`,
`HIVE_AGENT_ROOT`, `HIVE_CORE_DIR` and `HIVE_BRIDGE_TIMEOUT_MARGIN_S` reach WSL through `WSLENV`; a
Windows path in `HIVE_ROS_SETUP` is converted to `/mnt/<drive>/...`.
`HIVE_SIM_TIME_SCALE` (default 1.0) speeds up or slows down the fake robots.

### Running against hive-agent (`--agents`)

Run it from inside Linux (an Ubuntu terminal, or a WSL shell on Windows), not from PowerShell: the
agent fleet, its maps and the bridge core all live on the Linux filesystem.

1. In the hive-agent repo, run `scripts/fleet_up.sh` and wait for `FLEET: UP`. It starts the robots,
   `/hive/fleet_control` and rosbridge on `127.0.0.1:9090`. Never run the fake fleet at the same time:
   both would serve `/<robot>/execute_skill`.
2. Build the bridge core with the v2 patch once (below). Every skill's wait then follows its own
   `timeout_s`; an unpatched or v1-only core cuts every goal at 120 s, and `--agents` refuses it,
   naming the build command.
3. In this repo:

   ```bash
   export HIVE_AGENT_ROOT=$HOME/hive_ws/src/agent   # the hive-agent repo root: agent maps are read from its runs/
   npm run hive -- --agents --no-open
   ```

`--agents` needs `HIVE_GATEWAY=synapse` (the default) and does not go with `--no-bridge`,
`--no-executive` or `--backend-only`. It starts no fleet: it waits up to 60 s for :9090 and otherwise
stops with the `fleet_up.sh` instruction. It reads `<HIVE_CORE_DIR or ~/.hive-bridge/core>/package.json`
before anything starts. `HIVE_SIM_WORLD` is ignored (an agent fleet runs the world it has); scenario
`known` and simulator faults are refused. Without `HIVE_AGENT_ROOT` it warns, and the Map tab cannot
read an agent's map. `HIVE_BRIDGE_TIMEOUT_MARGIN_S` (default 30) is the bridge's wait past a skill's
`timeout_s`. `--no-open` keeps Vite from opening a browser; open http://127.0.0.1:5173 yourself.

To view it from another machine without changing the `127.0.0.1` binding, forward the three ports
over SSH from that machine:

```bash
ssh -N -L 5173:127.0.0.1:5173 -L 8787:127.0.0.1:8787 -L 8788:127.0.0.1:8788 <host>
```

Then open http://127.0.0.1:5173 there. The origin is unchanged, so the car backend and the Executive
accept it. That machine must not run its own Hive at the same time: its 5173, 8787 and 8788 are the
forwarded ones.

### Ports and the Executive venv

| Port | Process |
| --- | --- |
| 5173 | Vite (strict; the car backend accepts only this origin) |
| 8787 | car backend (`backend/server.py`) |
| 8788 | Executive (`python -m hive_exec`, FastAPI, under `/api/exec`) |
| 8790 | Synapse bridge (`bridge/server.mjs`) |
| 9090 | rosbridge: the fake fleet's, or with `--agents` the hive-agent fleet's (the launcher does not start that one) |

The fake fleet runs on `ROS_DOMAIN_ID=77` with LOCALHOST discovery and Cyclone DDS, whatever the
shell inherits; the cars use 42, 43 and 44. The bridge and rosbridge refuse any WebSocket
handshake that carries an `Origin` header, so a web page cannot drive the fleet.

The Executive runs from its own venv, `~/.venvs/hive-exec` (inside WSL on Windows). Create it once:

```bash
python3 -m venv ~/.venvs/hive-exec
~/.venvs/hive-exec/bin/pip install -r backend/requirements.txt
```

Set `HIVE_EXEC_PYTHON` to use another interpreter. The car backend keeps using system `python3`.

### Building the bridge and the fake fleet

Once, inside Ubuntu 24.04 (WSL on Windows), with Node 20 or newer in WSL:

```bash
sudo apt install ros-jazzy-rosbridge-suite ros-jazzy-rmw-cyclonedds-cpp build-essential python3-colcon-common-extensions
bash ros/build.sh                                    # hive_interfaces + hive_fake_robots, colcon build into ~/hive_ros_ws
HIVE_CORE_PATCH=1 bash bridge/scripts/build-core.sh  # @corebrum/core 0.8.16 at the pinned Synapse commit + patches v1 and v2, into ~/.hive-bridge/core
```

`HIVE_CORE_PATCH=1` applies every `bridge/patches/*.patch` in order and stamps the last one into the
core's `package.json` (`"hive": {"synapse_commit", "patch"}`). The v2 patch
(`corebrum-core-rosbridge-actions.v2.patch`) lets the bridge set each goal's wait to `timeout_s` +
`HIVE_BRIDGE_TIMEOUT_MARGIN_S` instead of the core's fixed 120 s; `--agents` needs it. To build a core
somewhere else, set `HIVE_BRIDGE_HOME` (the core lands in `$HIVE_BRIDGE_HOME/core`) and point the
bridge and launcher at it with `HIVE_CORE_DIR`:

```bash
HIVE_BRIDGE_HOME=$HOME/.hive-bridge-a8 HIVE_CORE_PATCH=1 bash bridge/scripts/build-core.sh
export HIVE_CORE_DIR=$HOME/.hive-bridge-a8/core
```

Then, with the fake fleet and bridge running (`npm run hive` starts both):

```bash
node bridge/check.mjs          # 8 Synapse compatibility checks against rosbridge
node bridge/origin-check.mjs   # localhost hardening (5 checks)
cd backend && ~/.venvs/hive-exec/bin/python scripts/b_e2e.py   # 12 mission stories through Synapse
```

`node bridge/timeout-check.mjs` checks the per-goal wait. Start the bridge for it with
`HIVE_BRIDGE_TIMEOUT_MARGIN_S=2`: a `hang_scan` goal with `timeout_s` 5 must end, canceled, as
`uncertain` `transport_lost` well before 15 s. On a core without the v2 patch it fails. It is kept out
of `check.mjs`, whose 8 results hive-agent's gate counts.

Details, the pinned dependency and the limits: [docs/delivery-b-agenticros.md](docs/delivery-b-agenticros.md).
What a real instance agent must implement: [docs/instance-agent-contract.md](docs/instance-agent-contract.md).
What the shared map must provide: [docs/shared-map-contract.md](docs/shared-map-contract.md).

### Executive tests

Run from the repo root inside WSL (one interpreter cannot run both sets):

```bash
# car backend (system python3)
python3 -m pytest backend/tests -q --ignore=backend/tests/test_api.py --ignore=backend/tests/test_contracts.py --ignore=backend/tests/test_executive.py --ignore=backend/tests/test_validator.py --ignore-glob='backend/tests/test_llm_*'
# Executive (hive-exec venv)
~/.venvs/hive-exec/bin/python -m pytest backend/tests/test_api.py backend/tests/test_contracts.py backend/tests/test_executive.py backend/tests/test_validator.py backend/tests/test_llm_*.py -q
```

## Build

```bash
npm run build
```

## How Hive talks to a robot

On Connect, the backend starts one worker process for the robot, with a long-lived `rclpy` node
(`hive_operator_domain_<n>`) scoped to that one robot:

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=<ROBOT_DOMAIN_ID>
unset ROS_LOCALHOST_ONLY
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export ROS_STATIC_PEERS='<ROBOT_IP>'
```

The worker keeps its publishers for `/cmd_vel`, `/gripper_open` and `/hive/command` open, so a button
press goes out within milliseconds instead of waiting about a second for DDS to discover the robot again.

Each robot profile stores its own ROS domain ID (auto-assigned from `42`, editable when adding, and
unique per robot), so several robots can all use `/cmd_vel` without hearing each other.

| Action | What the worker does |
| --- | --- |
| Connect | Starts the worker and gives DDS up to 2.5 s to find the robot (less once something listens on `/cmd_vel`), then reports its nodes, topics and `/cmd_vel` subscriber count. Fails if no node answers; warns if nothing subscribes to `/cmd_vel`. |
| Drive (hold) | Publishes the `Twist` at once, then 10 times a second for as long as the control is held. Refused with a clear error if nothing listens on `/cmd_vel`. |
| Stop / release | Publishes a zero `Twist` at once and ends the stream |
| Gripper | Publishes `std_msgs/msg/Bool` on `/gripper_open` (`true` opens), waiting up to 4 s for a listener |
| Command log | Publishes `std_msgs/msg/String` on `/hive/command`, waiting up to 4 s for a listener |
| Status (every 10 s) | Reads the worker's live ROS graph; a robot with no nodes is marked Lost contact. The reply also carries the newest stop confirmation, so Home cards stay current |

Velocities scale with the power slider (20 to 100%, default 50%): at 50% forward and backward are `linear.x = ±0.25` and rotation is `angular.z = ±2.5`; 100% is wheel speed 0.5 m/s (the car's full throttle). The power is sent with each drive command and clamped server-side.

### Safety

- **Hold to drive.** `/cmd_vel` streams at 10 Hz (reliable, KeepLast(1), so a Wi-Fi stall never replays old commands) only while a control (button, or W A S D / arrows) is held. Releasing it, pressing Stop or Space, the window losing focus, or the tab closing all stop the robot. A stop is sent as a burst of 5 zero messages over about 200 ms, and Hive then watches the car's `ros_data` echo and keeps resending the stop every 200 ms for up to 5 s until a zero line comes back. The mode line says "Stopped" only once the car confirms; until then it says "Stopping…", and a stop the car never confirms shows "Stop not confirmed" in red on the drive pad, the dock and the robot's Home card.
- **Deadman.** While driving, the page sends a keepalive every 250 ms. If keepalives stop for 1 s (browser crash, closed laptop, dropped Wi-Fi), the worker stops the robot itself.
- **Commands stay in order.** The page numbers its drive and gripper commands; one that arrives after a newer one (a slow request on a busy network) is rejected with `409` instead of being applied, so a late drive command can never undo a stop. Driving and the gripper are ordered separately.
- **Hive does not give up on a connection.** If Connect fails, or a connected robot stops answering (checked every 10 s, and on every drive and keepalive), Hive keeps retrying (after 1, 2, 3, then every 5 s) until the robot answers again or you press Disconnect. Driving stops while it reconnects; press the control again once it is back. Only problems retrying cannot fix (a bad address, ROS 2 not installed) stop the retries. A worker that crashes is restarted by the backend on the next command. Every new worker sends the car a stop before anything else, so a crash mid-drive cannot leave the car running; the page then says "Reconnected — stop sent".
- **The Activity panel on each robot's page shows exactly what Hive did:** every request (connect, status, drive with its command number, gripper, disconnect), how long it took, what came back, the backend's error code and message, each release with its keepalive count, and each reconnect attempt. The backend terminal also logs every drive, stop, deadman stop and worker crash.
- **Disconnect stops the robot** before letting it go. Stopping the backend (Ctrl+C) stops every robot it is driving, and a worker whose backend dies (even `kill -9`) stops its robot before it exits. If a backend is left running after its terminal is gone (port 8787 already in use), stop it with `wsl pkill -f backend/server.py` on Windows or `pkill -f backend/server.py` on Ubuntu; its workers stop their robots as they exit.
- **Only Hive can call the backend.** Requests from other web origins are refused (set `HIVE_ALLOWED_ORIGINS` to change the list), so another website open in your browser cannot drive a robot.

## What each robot needs

1. ROS 2 Jazzy (or another distro whose DDS can discover Jazzy), on the same network as the laptop.
2. `ROS_DOMAIN_ID` set to the domain you entered for it in Hive.
3. A driver node subscribed to `/cmd_vel` (`geometry_msgs/msg/Twist`). Hive's drive commands do nothing without one, and Connect will warn you.
4. Optional: a subscriber on `/gripper_open` (`std_msgs/msg/Bool`) for the Gripper RC Car, and on `/hive/command` (`std_msgs/msg/String`) to receive the command log's text. Hive only delivers the text; a node on the robot has to act on it.
5. Discovery that reaches the laptop: either the robot's default discovery (`ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET`) or `ROS_STATIC_PEERS=<laptop IP>`.
6. A `/cmd_vel` timeout on the robot side is still a good idea (stop if no `Twist` arrives for, say, 0.5 s). Hive streams at 10 Hz while driving, so a timeout like that only trips if the laptop or the network fails.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `HIVE_ROS_SETUP` | `/opt/ros/jazzy/setup.bash` | ROS 2 setup script the backend sources |
| `HIVE_BACKEND_HOST` / `HIVE_BACKEND_PORT` | `127.0.0.1` / `8787` | Where the backend listens |
| `HIVE_ALLOWED_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173` (and `:4173`) | Web origins allowed to use the API |
| `HIVE_COMMAND_TOPIC` | `/hive/command` | Topic for the command log's text |
| `VITE_HIVE_API_URL` | `http://127.0.0.1:8787/api` | Where the front end finds the backend |

## API

All routes are `POST` with a JSON body of `{"ip": "<robot IP>", "domain_id": <n>, ...}` except
`GET /api/health`, which also reports whether the ROS 2 setup script exists.

| Route | Extra fields | Returns |
| --- | --- | --- |
| `/api/robots/connect` | | `nodes`, `topics`, `cmd_vel_subscribers`, `warnings` |
| `/api/robots/status` | | `nodes` |
| `/api/robots/drive` | `action`: `forward` `backward` `left` `right` `stop`; optional `session`, `seq` | `streaming` |
| `/api/robots/drive/keepalive` | | `streaming` |
| `/api/robots/control` | `action`: a drive action, `stop`, `gripper_open`, `gripper_close` (one-shot); optional `session`, `seq` | `topic` |
| `/api/robots/command` | `text` (up to 500 characters) | `topic` |
| `/api/robots/disconnect` | | `stopped` |

`session` (any id, one per browser tab) and `seq` (a number that rises with every command) are how the
page keeps commands in order: the backend rejects a command whose `seq` is not higher than the last
one it applied from the same `session`. Leave them out and the command is always applied (the
tab-close stop does this).

Errors come back as `{"ok": false, "error": "..."}` with a status code: `400` bad input, `403` origin
refused, `409` replaced by a newer command, `502` the robot did not answer or nothing listened,
`503` ROS 2 not installed, `504` timed out.

## Testing without robots

`backend/test/` has a mock of `rclpy` with three simulated robots and an end-to-end suite (see below)
that verifies what each simulated robot actually received. See `backend/test/README.md`.

## First run with the real robots

1. `npm run hive`, and check the sidebar reads "Backend online · ROS 2 ready".
2. Add the robot with its IP and the domain it runs on; press Connect. You should see "Found N nodes and M topics", and no `/cmd_vel` warning.
3. With the wheels off the ground, hold Forward for a second and release: the wheels should turn, then stop.
4. Hold W, then click outside the browser window: the robot should stop.
5. Hold a direction and close the tab: the robot should stop within about a second (deadman).
6. Press Disconnect: the robot should stop.

## Project Structure

- `src/`: React frontend
- `backend/`: Python backend and per-robot ROS 2 workers
- `backend/test/`: mock `rclpy` and end-to-end tests
- `backend/hive_exec/`: the Executive (FastAPI on :8788): planner, validator, allocator, scheduler, recovery, LLM provider store and router
- `bridge/`: the Synapse bridge (:8790) and its checks; `ros/`: `hive_interfaces` (ExecuteSkill, FleetControl) and the fake fleet
- `public/models/`: the robots' CAD models (GLB) and their credits
- `scripts/hive.mjs`: combined launcher for backend and frontend (starts the backend in WSL on Windows)
- `docs/robot-setup.md`: per-car domains, Pi and Windows firewall setup, hardware checklist

