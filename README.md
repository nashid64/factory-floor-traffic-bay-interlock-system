# Factory Floor Traffic & Bay Interlock

This project is a small, runnable simulation of a factory-floor traffic interlock. It models four shared directions, vehicle queues, signal phases, operator commands, emergency preemption, and a simulated PLC. The goal is to make the safety rules visible and testable—not to connect this code directly to real factory hardware.

The backend owns the system state. The React dashboard sends events and operator intents, then polls the backend for the latest state and audit history.

## What is included

- FastAPI REST API for telemetry, junctions, operator commands, controller simulation, and audit history.
- A framework-independent Python domain engine for queue scoring, signal transitions, and safety checks.
- SQLite persistence for junction state, processed event IDs, and audit logs.
- A simulated controller that tracks desired and actual signals and enters a red fail-safe state on NACK, OFFLINE, or ACK timeout.
- A React/Vite operator dashboard with live polling, queue controls, junction creation, filters, and a concurrent stress test.
- Domain and adapter tests in `backend/tests/test_safety.py`.

## Architecture

```text
React operator dashboard
        |
        | REST / JSON
        v
FastAPI transport layer (backend/api)
        |
        v
Junction domain engine (backend/domain)
        |
        +---- SQLite persistence adapter
        |
        +---- Simulated controller adapter
```

The domain engine does not depend on FastAPI or React. API handlers validate requests, acquire a lock for the target junction, call the domain engine, synchronize the simulated controller, and persist the result.

## Run locally

Use separate terminals for the backend and frontend. Start the backend from its directory because the SQLite database path is relative to the current working directory.

### Backend (Windows PowerShell)

```powershell
Set-Location .\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
```

The API listens at `http://localhost:8000`. FastAPI's interactive API documentation is at `http://localhost:8000/docs`; its OpenAPI schema is at `http://localhost:8000/openapi.json`.

### Backend (macOS/Linux)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn api.main:app --reload
```

### Frontend

In another terminal:

```bash
cd frontend
npm install
npm run dev
```

Vite prints the local dashboard URL, normally `http://localhost:5173`. The frontend defaults to `http://localhost:8000/api`. To override it locally, copy `frontend/.env.example` to `frontend/.env.local` and set `VITE_API_BASE` to your backend URL.

### Tests and frontend checks

Run backend tests from the `backend` directory:

```bash
python -m pytest -q
```

Run frontend checks from `frontend`:

```bash
npm run build
npm run lint
```

The test suite covers domain safety rules, emergency priority, event-ID claims, controller fail-safe behavior, and recovery of a delayed-ACK deadline. It does not yet include full HTTP-to-browser integration tests. The current frontend lint command exits successfully but reports existing warnings in `App.jsx`.

## API overview

All routes below are relative to the API base URL, `http://localhost:8000`.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Check API status and active junction count. |
| `GET` | `/api/junctions` | List junctions and their current state. |
| `POST` | `/api/junctions` | Create a junction using an ID and name. |
| `GET` | `/api/junctions/{junction_id}` | Get one junction's signals, mode, phase, and queues. |
| `POST` | `/api/telemetry/events` | Submit a vehicle arrival or clearance event. |
| `POST` | `/api/junctions/{junction_id}/commands` | Submit an operator intent. |
| `POST` | `/api/controller/ack` | Simulate ACK, NACK, OFFLINE, or DELAYED_ACK. |
| `GET` | `/api/junctions/{junction_id}/history` | Read the latest audit entries, with optional filters. |

### Telemetry values

`POST /api/telemetry/events` requires:

- `event_id`: unique event identifier.
- `junction_id`: target junction (defaults to `junction-a`).
- `event_type`: `VEHICLE_ARRIVED` or `VEHICLE_CLEARED`.
- `direction`: `NORTH`, `SOUTH`, `EAST`, or `WEST`.
- `vehicle_id`: identifier for the vehicle.
- `vehicle_type`: `EMERGENCY`, `TRUCK`, `FORKLIFT`, or `EMPLOYEE_VEHICLE`.
- `sequence_no`: non-negative sequence number for that vehicle.
- `timestamp`: Unix timestamp in seconds.

For example, an arrival event has this shape:

```json
{
  "event_id": "evt-unique-001",
  "junction_id": "junction-a",
  "event_type": "VEHICLE_ARRIVED",
  "direction": "NORTH",
  "vehicle_id": "truck-001",
  "vehicle_type": "TRUCK",
  "sequence_no": 1,
  "timestamp": 1796570000.0
}
```

Replace the example timestamp with the event's current Unix timestamp before sending it. The API docs at `/docs` can also be used to try the endpoints interactively.

### Operator commands

`POST /api/junctions/{junction_id}/commands` accepts:

- `MANUAL_GREEN_REQUEST` with a `direction`.
- `RETURN_TO_AUTOMATIC` without a direction.
- `RESET_FAULT` to clear the simulated controller fault and restart at all-red.

Emergency mode takes precedence over manual mode. A manual request is rejected while an emergency is active.

### Controller simulation

`POST /api/controller/ack` accepts a `junction_id` and one of:

- `ACK`: synchronize actual signals with desired signals.
- `NACK` or `OFFLINE`: enter DEGRADED and simulate an independent safety relay forcing all signals red.
- `DELAYED_ACK`: start a five-second ACK deadline. If no ACK arrives before it expires, enter DEGRADED and force all signals red.

### History filters

`GET /api/junctions/{junction_id}/history` accepts optional `event_type`, `direction`, and `mode` query parameters. The API returns up to the latest 100 matching rows.

## Safety and state-machine rules

### Signal invariants

- North/South and East/West must not be green at the same time.
- Direct Green-to-Green transitions are rejected by the domain engine.
- A normal change between axes uses a five-second Yellow phase followed by two seconds of All-Red before the next Green phase.
- The minimum Green duration is six seconds.
- Clients submit events or operator intents; there is no API for writing raw signal colors.
- Desired and actual signals are stored separately. A controller fault or expired delayed ACK enters DEGRADED mode and simulates all-red output.

The phase timer is advanced by a non-blocking one-second background task, not by sleeping inside an HTTP request.

### Scheduling formula

For an axis with queued vehicles, the scheduler calculates:

```text
axis score =
    (number of queued vehicles * 10)
  + highest vehicle priority on that axis
  + (oldest wait on that axis in seconds * 2)
  + starvation bonus
```

Vehicle priorities are `EMERGENCY = 1000`, `TRUCK = 30`, `FORKLIFT = 20`, and `EMPLOYEE_VEHICLE = 10`. The starvation bonus is 500 when the oldest wait on an axis reaches 25 seconds. If scores tie, North/South wins. Emergency and manual modes select their requested axis instead of using this score.

### Emergency and manual policy

- The oldest queued emergency vehicle, based on its event timestamp, determines the emergency axis.
- A newer emergency does not replace an older emergency's priority. If the oldest is cleared while another remains, priority moves to the next oldest.
- Emergency mode overrides manual mode. Manual requests are rejected while emergency mode is active.
- Manual mode expires after 30 seconds and returns to automatic scheduling.
- `RETURN_TO_AUTOMATIC` exits manual mode immediately, but is rejected during an active emergency.
- Clearing a vehicle by matching its `vehicle_id` removes that vehicle. If the ID is not in the selected queue, the engine removes the oldest vehicle from that queue. The dashboard's direction-based Clear Vehicle action intentionally uses this FIFO behavior.

## Concurrency strategy

Each junction has an in-memory `asyncio.Lock`. Telemetry, commands, controller operations, and the background ticker use that junction's lock before mutating its state. This prevents those operations from interleaving within a single backend process.

Processed event IDs are claimed with SQLite's unique `event_id` key using an atomic insert. This prevents the same ID from being processed twice, including when duplicate submissions target different junctions.

**Current deployment assumption:** run one backend worker. The engine registry and `asyncio` locks are process-local; multiple Uvicorn workers or multiple backend instances would each have separate in-memory state and locks. A multi-instance deployment needs shared state and cross-process coordination, such as a database-backed actor/locking strategy.

## Persistence and crash recovery

SQLite stores each junction's mode, phase, timer, signals, queues, sequence numbers, controller status, emergency/manual state, and delayed-ACK deadline. Audit entries and processed event IDs are stored separately.

On startup:

1. If no junction state exists, the backend seeds `junction-a`.
2. If the saved phase was Yellow or an intermediate All-Red transition, recovery resets the phase and both signal maps to All-Red.
3. The recovered state is logged as a crash-recovery audit event.
4. A persisted delayed-ACK deadline is checked by the background ticker; an expired deadline enters fail-safe mode.

This is a basic single-process recovery strategy, not a transactional multi-instance design. State, audit, and processed-event records are written through separate SQLite operations, so a process crash between writes can leave them temporarily inconsistent.

## Assumptions and known limitations

- This is a simulation for assessment and demonstration. The simulated independent safety relay is not a substitute for validating real PLC or factory safety hardware.
- Emergency ordering depends on the timestamp supplied by the telemetry producer; producer clocks should be synchronized.
- SQLite is suitable for the local single-process assessment setup, not a horizontally scaled live service.
- The frontend currently points to `localhost`; it is not configured for a public backend URL yet.
- The API currently has permissive CORS and no authentication. Do not expose it publicly as-is.
- The stress test is a demonstration tool, not a full load test. Its manual request may be rejected when an emergency wins the race; that is an expected arbitration outcome.

## Implementation status and next steps

### Implemented

- REST API and generated OpenAPI/Swagger documentation.
- Framework-independent junction engine and signal safety checks.
- Queue scoring, starvation protection, emergency/manual arbitration, and timed phase transitions.
- SQLite persistence, startup recovery, audit history, and global event-ID claims.
- Simulated ACK, NACK, OFFLINE, and delayed-ACK timeout behavior.
- Live React dashboard, junction management, queue operations, controller controls, filters, and concurrent stress test.
- Backend tests for core domain and adapter behavior.

### Demo deployment: Vercel frontend + Render backend

Vercel is suitable for the static React frontend, but the FastAPI backend should run as a single, long-lived Python web service. Its background ticker, in-memory junction locks, and SQLite database are not a good fit for Vercel serverless functions.

#### 1. Deploy the backend on Render

Create a **Web Service** from this GitHub repository and configure:

- **Root Directory:** `backend`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn api.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/api/health`
- **Instances:** one instance; do not scale horizontally

Add a persistent disk mounted at `/var/data`, then set these environment variables:

```text
DATABASE_PATH=/var/data/factory_interlock.db
CORS_ORIGINS=https://<your-vercel-domain>
```

`CORS_ORIGINS` is a comma-separated list of exact frontend origins (no `/api` path). You can add a Vercel preview origin if you need it. Keep the service to one instance because the engine and locks are process-local. A persistent disk may require a paid hosting plan; check the provider's current plan details.

#### 2. Deploy the frontend on Vercel

Import the same GitHub repository into Vercel and set:

- **Root Directory:** `frontend`
- **Framework Preset:** Vite
- **Build Command:** `npm run build`
- **Output Directory:** `dist`
- **Environment Variable:** `VITE_API_BASE=https://<your-render-service>.onrender.com/api`

Deploy, then use the Vercel production URL as the exact `CORS_ORIGINS` value in Render. If you change either host's environment variables, redeploy that service. Check the backend at `/api/health` and `/docs`, then open the Vercel site and confirm the API-backed dashboard loads.

The `VITE_API_BASE` value is included in the public frontend bundle, so it must contain only the backend URL—never secrets. The API has no authentication; CORS is not an access-control mechanism. This deployment is for a simulated assessment demo only. Do not connect it to real industrial equipment or treat it as a production-safe control system.

For production, add authentication and stronger access controls, validate the deployed environment, and add HTTP integration tests. Multi-instance hosting also requires shared persistence and cross-process coordination.

## AI and tool usage

I used AI tools as development aids at different stages of the assessment:

- **Gemini** helped me understand the assessment brief and clarify what needed to be built.
- **Claude** assisted me with the system design, architecture, and backend development.
- **Copilot SDK in VS Code** helped me find bugs, debug the application, and run and review tests.

I reviewed and tested the implementation in a safe, simulated environment. Testing cannot guarantee that every bug or critical, unexpected failure has been found. Before any connection to real industrial equipment, experienced software and safety engineers should review and validate the code and its safety assumptions. This project is an assessment simulation, not certified safety-control software.
