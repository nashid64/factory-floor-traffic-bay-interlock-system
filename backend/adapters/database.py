import sqlite3
import json
from typing import Dict, List, Optional
from domain.models import (
    Axis, Direction, PhaseState, SystemMode,
    VehicleType, VehicleEntry, JunctionState
)


class SQLitePersistence:
    def __init__(self, db_path: str = "factory_interlock.db"):
        self.db_path = db_path
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS junctions (
                    junction_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    state_json TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS processed_events (
                    event_id TEXT PRIMARY KEY,
                    junction_id TEXT NOT NULL,
                    processed_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    junction_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    details TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)

    def try_mark_event_processed(self, event_id: str, junction_id: str, timestamp: float) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO processed_events (event_id, junction_id, processed_at) VALUES (?, ?, ?)",
                (event_id, junction_id, timestamp)
            )
            return cursor.rowcount == 1

    def save_junction(self, state: JunctionState):
        payload = {
            "junction_id": state.junction_id,
            "name": state.name,
            "mode": state.mode.value,
            "phase": state.phase.value,
            "phase_timer": state.phase_timer,
            "desired_signals": state.desired_signals,
            "actual_signals": state.actual_signals,
            "controller_status": state.controller_status,
            "controller_ack_deadline": state.controller_ack_deadline,
            "queues": {
                d: [
                    {
                        "vehicle_id": v.vehicle_id,
                        "vehicle_type": v.vehicle_type.value,
                        "direction": v.direction.value,
                        "arrived_at": v.arrived_at
                    }
                    for v in q
                ]
                for d, q in state.queues.items()
            },
            "last_sequence_no": state.last_sequence_no,
            "manual_target_axis": state.manual_target_axis.value if state.manual_target_axis else None,
            "manual_expires_at": state.manual_expires_at,
            "emergency_axis": state.emergency_axis.value if state.emergency_axis else None,
            "last_green_axis": state.last_green_axis.value if state.last_green_axis else None,
            "updated_at": state.updated_at,
        }
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO junctions (junction_id, name, state_json) VALUES (?, ?, ?)",
                (state.junction_id, state.name, json.dumps(payload))
            )

    def load_all_junctions(self) -> Dict[str, JunctionState]:
        result: Dict[str, JunctionState] = {}
        with self._connect() as conn:
            rows = conn.execute("SELECT state_json FROM junctions").fetchall()
            for r in rows:
                data = json.loads(r["state_json"])
                state = JunctionState(
                    junction_id=data["junction_id"],
                    name=data["name"],
                    mode=SystemMode(data["mode"]),
                    phase=PhaseState(data["phase"]),
                    phase_timer=data["phase_timer"],
                    desired_signals=data["desired_signals"],
                    actual_signals=data["actual_signals"],
                    controller_status=data.get("controller_status", "ONLINE"),
                    controller_ack_deadline=data.get("controller_ack_deadline"),
                    queues={
                        d: [
                            VehicleEntry(
                                vehicle_id=v["vehicle_id"],
                                vehicle_type=VehicleType(v["vehicle_type"]),
                                direction=Direction(v["direction"]),
                                arrived_at=v["arrived_at"]
                            )
                            for v in q
                        ]
                        for d, q in data["queues"].items()
                    },
                    last_sequence_no=data.get("last_sequence_no", {}),
                    manual_target_axis=Axis(data["manual_target_axis"]) if data.get("manual_target_axis") else None,
                    manual_expires_at=data.get("manual_expires_at"),
                    emergency_axis=Axis(data["emergency_axis"]) if data.get("emergency_axis") else None,
                    last_green_axis=Axis(data["last_green_axis"]) if data.get("last_green_axis") else None,
                    updated_at=data.get("updated_at", "")
                )
                result[state.junction_id] = state
        return result

    def append_audit_logs(self, logs: List[Dict]):
        if not logs:
            return
        with self._connect() as conn:
            conn.executemany(
                """INSERT INTO audit_logs
                   (junction_id, event_type, direction, mode, phase, details, timestamp)
                   VALUES (:junction_id, :event_type, :direction, :mode, :phase, :details, :timestamp)""",
                logs
            )

    def get_audit_logs(
        self,
        junction_id: str,
        event_type: Optional[str] = None,
        direction: Optional[str] = None,
        mode: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict]:
        query = "SELECT * FROM audit_logs WHERE junction_id = ?"
        params: List = [junction_id]
        if event_type:
            query += " AND event_type = ?"
            params.append(event_type)
        if direction:
            query += " AND direction = ?"
            params.append(direction)
        if mode:
            query += " AND mode = ?"
            params.append(mode)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
