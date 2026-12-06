import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import Dict, Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from domain.models import JunctionState, PhaseState, SystemMode
from domain.engine import JunctionDomainEngine
from adapters.database import SQLitePersistence
from adapters.controller import SimulatedControllerAdapter
from api.schemas import (
    TelemetryEventRequest, OperatorCommandRequest,
    ControllerAckRequest, CreateJunctionRequest
)

db = SQLitePersistence(os.environ.get("DATABASE_PATH", "factory_interlock.db"))
controller = SimulatedControllerAdapter()
engines: Dict[str, JunctionDomainEngine] = {}
locks: Dict[str, asyncio.Lock] = {}
cors_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "*").split(",")
    if origin.strip()
]


def _recover_or_seed_junctions():
    saved = db.load_all_junctions()
    if not saved:
        default_state = JunctionState(junction_id="junction-a", name="Junction A (Main Assembly Corridor)")
        engine = JunctionDomainEngine(default_state)
        engine._log("SYSTEM_INIT", "Seeded default Junction A")
        db.save_junction(default_state)
        db.append_audit_logs(engine.audit_events)
        engine.audit_events.clear()
        engines["junction-a"] = engine
        locks["junction-a"] = asyncio.Lock()
    else:
        for j_id, state in saved.items():
            # Crash Recovery Protocol: If killed mid-transition (YELLOW/ALL_RED_TO_*), fail-safe to ALL_RED
            if state.phase in (PhaseState.NS_YELLOW, PhaseState.EW_YELLOW, PhaseState.ALL_RED_TO_EW, PhaseState.ALL_RED_TO_NS):
                state.phase = PhaseState.ALL_RED
                state.phase_timer = 0
                state.desired_signals = {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"}
                state.actual_signals = dict(state.desired_signals)
            engine = JunctionDomainEngine(state)
            engine._log("CRASH_RECOVERY", f"Recovered state from SQLite (Phase: {state.phase.value}, Mode: {state.mode.value})")
            db.save_junction(state)
            db.append_audit_logs(engine.audit_events)
            engine.audit_events.clear()
            engines[j_id] = engine
            locks[j_id] = asyncio.Lock()


async def _background_ticker():
    while True:
        await asyncio.sleep(1.0)
        now = time.time()
        for j_id in list(engines.keys()):
            async with locks[j_id]:
                engine = engines[j_id]
                prev_phase = engine.state.phase
                prev_timer = engine.state.phase_timer
                engine.tick(now)
                _sync_controller(engine, now)
                if engine.audit_events or engine.state.phase != prev_phase or engine.state.phase_timer != prev_timer:
                    db.save_junction(engine.state)
                    if engine.audit_events:
                        db.append_audit_logs(engine.audit_events)
                        engine.audit_events.clear()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _recover_or_seed_junctions()
    ticker_task = asyncio.create_task(_background_ticker())
    yield
    ticker_task.cancel()


app = FastAPI(
    title="Factory Floor Traffic & Bay Interlock System",
    version="3.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _serialize_junction(engine: JunctionDomainEngine) -> dict:
    s = engine.state
    now = time.time()
    return {
        "junction_id": s.junction_id,
        "name": s.name,
        "mode": s.mode.value,
        "phase": s.phase.value,
        "phase_timer": s.phase_timer,
        "desired_signals": s.desired_signals,
        "actual_signals": s.actual_signals,
        "controller_status": s.controller_status,
        "queues": {
            d: [
                {"vehicle_id": v.vehicle_id, "vehicle_type": v.vehicle_type.value, "wait_sec": round(now - v.arrived_at, 1)}
                for v in q
            ]
            for d, q in s.queues.items()
        },
        "queue_counts": {d: len(q) for d, q in s.queues.items()},
    }


def _sync_controller(engine: JunctionDomainEngine, now: Optional[float] = None):
    previous_status = engine.state.controller_status
    controller.sync_signals(engine.state, now)
    if previous_status == "DELAYED_ACK" and engine.state.controller_status == "ACK_TIMEOUT":
        engine._log("CONTROLLER_TIMEOUT", "Delayed controller ACK timed out; entered FAIL_SAFE mode.")


@app.get("/api/health")
def health_check():
    return {"status": "ONLINE", "junctions_active": len(engines)}


@app.get("/api/junctions")
def list_junctions():
    return [_serialize_junction(e) for e in engines.values()]


@app.post("/api/junctions")
async def create_junction(req: CreateJunctionRequest):
    j_id = req.junction_id.strip().lower().replace(" ", "-")
    if j_id in engines:
        raise HTTPException(status_code=409, detail="Junction ID already exists")
    state = JunctionState(junction_id=j_id, name=req.name.strip())
    engine = JunctionDomainEngine(state)
    engine._log("JUNCTION_CREATED", f"Created junction {req.name}")
    db.save_junction(state)
    db.append_audit_logs(engine.audit_events)
    engine.audit_events.clear()
    engines[j_id] = engine
    locks[j_id] = asyncio.Lock()
    return _serialize_junction(engine)


@app.get("/api/junctions/{junction_id}")
async def get_junction(junction_id: str):
    if junction_id not in engines:
        raise HTTPException(status_code=404, detail="Junction not found")
    async with locks[junction_id]:
        return _serialize_junction(engines[junction_id])


@app.post("/api/telemetry/events")
async def post_telemetry_event(req: TelemetryEventRequest):
    if req.junction_id not in engines:
        raise HTTPException(status_code=404, detail=f"Junction {req.junction_id} not found")

    async with locks[req.junction_id]:
        # SQLite's unique event_id claim also deduplicates across junction locks.
        if not db.try_mark_event_processed(req.event_id, req.junction_id, req.timestamp):
            return {"accepted": False, "duplicate": True, "message": f"Duplicate event_id {req.event_id} ignored"}

        engine = engines[req.junction_id]
        accepted, msg = engine.ingest_telemetry(
            event_type=req.event_type,
            vehicle_id=req.vehicle_id,
            vehicle_type=req.vehicle_type,
            direction=req.direction,
            sequence_no=req.sequence_no,
            timestamp=req.timestamp
        )
        _sync_controller(engine)
        db.save_junction(engine.state)
        if engine.audit_events:
            db.append_audit_logs(engine.audit_events)
            engine.audit_events.clear()

        return {"accepted": accepted, "message": msg, "state": _serialize_junction(engine)}


@app.post("/api/junctions/{junction_id}/commands")
async def post_operator_command(junction_id: str, req: OperatorCommandRequest):
    if junction_id not in engines:
        raise HTTPException(status_code=404, detail="Junction not found")

    async with locks[junction_id]:
        engine = engines[junction_id]
        accepted, msg = engine.handle_operator_command(req.command, req.direction)
        _sync_controller(engine)
        db.save_junction(engine.state)
        if engine.audit_events:
            db.append_audit_logs(engine.audit_events)
            engine.audit_events.clear()

        if not accepted:
            raise HTTPException(status_code=400, detail=msg)
        return {"accepted": True, "message": msg, "state": _serialize_junction(engine)}


@app.post("/api/controller/ack")
async def post_controller_ack(req: ControllerAckRequest):
    if req.junction_id not in engines:
        raise HTTPException(status_code=404, detail="Junction not found")

    async with locks[req.junction_id]:
        engine = engines[req.junction_id]
        msg = controller.apply_ack_simulation(engine.state, req.status)
        engine._log("CONTROLLER_SIM", msg)
        db.save_junction(engine.state)
        db.append_audit_logs(engine.audit_events)
        engine.audit_events.clear()
        return {"message": msg, "state": _serialize_junction(engine)}


@app.get("/api/junctions/{junction_id}/history")
def get_junction_history(
    junction_id: str,
    event_type: Optional[str] = Query(default=None),
    direction: Optional[str] = Query(default=None),
    mode: Optional[str] = Query(default=None)
):
    if junction_id not in engines:
        raise HTTPException(status_code=404, detail="Junction not found")
    return db.get_audit_logs(junction_id, event_type=event_type, direction=direction, mode=mode)
