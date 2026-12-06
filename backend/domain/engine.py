import time
from typing import Dict, List, Optional, Tuple
from .models import (
    Axis, Direction, PhaseState, SystemMode,
    VehicleType, VEHICLE_PRIORITY_WEIGHTS, VehicleEntry, JunctionState
)

YELLOW_DURATION = 5
ALL_RED_DURATION = 2
MIN_GREEN_DURATION = 6
MANUAL_OVERRIDE_TIMEOUT = 30
STARVATION_THRESHOLD = 25


class SafetyInvariantViolation(Exception):
    pass


class JunctionDomainEngine:
    def __init__(self, state: JunctionState):
        self.state = state
        self.audit_events: List[Dict] = []

    def _log(self, event_type: str, details: str, direction: Optional[str] = None):
        self.audit_events.append({
            "junction_id": self.state.junction_id,
            "event_type": event_type,
            "direction": direction or "ALL",
            "mode": self.state.mode.value,
            "phase": self.state.phase.value,
            "details": details,
            "timestamp": time.time()
        })

    def validate_safety_invariants(self, signals: Dict[str, str]):
        ns_green = signals.get("NORTH") == "GREEN" or signals.get("SOUTH") == "GREEN"
        ew_green = signals.get("EAST") == "GREEN" or signals.get("WEST") == "GREEN"
        if ns_green and ew_green:
            raise SafetyInvariantViolation("CRITICAL: Conflicting GREEN signals on NS and EW!")

    def _compute_signals_for_phase(self, phase: PhaseState) -> Dict[str, str]:
        mapping = {
            PhaseState.NS_GREEN: {"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"},
            PhaseState.NS_YELLOW: {"NORTH": "YELLOW", "SOUTH": "YELLOW", "EAST": "RED", "WEST": "RED"},
            PhaseState.EW_GREEN: {"NORTH": "RED", "SOUTH": "RED", "EAST": "GREEN", "WEST": "GREEN"},
            PhaseState.EW_YELLOW: {"NORTH": "RED", "SOUTH": "RED", "EAST": "YELLOW", "WEST": "YELLOW"},
            PhaseState.ALL_RED: {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"},
            PhaseState.ALL_RED_TO_EW: {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"},
            PhaseState.ALL_RED_TO_NS: {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"},
            PhaseState.DEGRADED: {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"},
        }
        signals = mapping[phase]
        self.validate_safety_invariants(signals)
        return signals

    def _transition_to(self, next_phase: PhaseState, timer: int):
        current = self.state.phase
        if (current == PhaseState.NS_GREEN and next_phase == PhaseState.EW_GREEN) or \
           (current == PhaseState.EW_GREEN and next_phase == PhaseState.NS_GREEN):
            raise SafetyInvariantViolation("CRITICAL: Direct GREEN -> GREEN transition forbidden!")

        self.state.phase = next_phase
        self.state.phase_timer = timer
        self.state.desired_signals = self._compute_signals_for_phase(next_phase)
        if next_phase == PhaseState.NS_GREEN:
            self.state.last_green_axis = Axis.NS
        elif next_phase == PhaseState.EW_GREEN:
            self.state.last_green_axis = Axis.EW
        self._log("PHASE_TRANSITION", f"Transitioned {current.value} -> {next_phase.value} ({timer}s)")

    def ingest_telemetry(
        self,
        event_type: str,
        vehicle_id: str,
        vehicle_type: VehicleType,
        direction: Direction,
        sequence_no: int,
        timestamp: float
    ) -> Tuple[bool, str]:
        prev_seq = self.state.last_sequence_no.get(vehicle_id, -1)
        if sequence_no <= prev_seq:
            return False, f"Ignored stale sequence_no {sequence_no} (last: {prev_seq})"
        self.state.last_sequence_no[vehicle_id] = sequence_no

        dir_key = direction.value
        if event_type == "VEHICLE_ARRIVED":
            if any(v.vehicle_id == vehicle_id for v in self.state.queues[dir_key]):
                return False, f"Vehicle {vehicle_id} already in {dir_key} queue"
            entry = VehicleEntry(vehicle_id, vehicle_type, direction, timestamp)
            self.state.queues[dir_key].append(entry)
            self._log("VEHICLE_ARRIVED", f"{vehicle_type.value} ({vehicle_id}) arrived at {dir_key}", dir_key)

            if vehicle_type == VehicleType.EMERGENCY and self.state.mode != SystemMode.DEGRADED:
                self._trigger_emergency()
            return True, "Vehicle arrived recorded"

        elif event_type == "VEHICLE_CLEARED":
            queue = self.state.queues[dir_key]
            if len(queue) == 0:
                return False, f"Queue for {dir_key} is already 0; cannot drop below 0"
            filtered = [v for v in queue if v.vehicle_id != vehicle_id]
            if len(filtered) < len(queue):
                self.state.queues[dir_key] = filtered
            else:
                self.state.queues[dir_key].pop(0)
            self._log("VEHICLE_CLEARED", f"Vehicle {vehicle_id} cleared from {dir_key}", dir_key)

            if self.state.mode == SystemMode.EMERGENCY:
                self._check_emergency_resolved()
            return True, "Vehicle cleared recorded"

        return False, "Unsupported event_type"

    def _priority_emergency(self) -> Optional[VehicleEntry]:
        emergencies = [
            vehicle
            for queue in self.state.queues.values()
            for vehicle in queue
            if vehicle.vehicle_type == VehicleType.EMERGENCY
        ]
        return min(emergencies, key=lambda vehicle: vehicle.arrived_at) if emergencies else None

    def _apply_emergency_preemption(self, target_axis: Axis):
        if target_axis == Axis.NS:
            if self.state.phase == PhaseState.EW_GREEN:
                self._transition_to(PhaseState.EW_YELLOW, YELLOW_DURATION)
            elif self.state.phase == PhaseState.ALL_RED:
                self._transition_to(PhaseState.NS_GREEN, MIN_GREEN_DURATION)
        elif target_axis == Axis.EW:
            if self.state.phase == PhaseState.NS_GREEN:
                self._transition_to(PhaseState.NS_YELLOW, YELLOW_DURATION)
            elif self.state.phase == PhaseState.ALL_RED:
                self._transition_to(PhaseState.EW_GREEN, MIN_GREEN_DURATION)

    def _trigger_emergency(self):
        priority_vehicle = self._priority_emergency()
        if priority_vehicle is None:
            return

        target_axis = priority_vehicle.direction.to_axis()
        self.state.mode = SystemMode.EMERGENCY
        self.state.emergency_axis = target_axis
        self.state.manual_target_axis = None
        self._log(
            "EMERGENCY_PREEMPTION",
            f"Emergency preemption triggered for {target_axis.value}",
            priority_vehicle.direction.value
        )
        self._apply_emergency_preemption(target_axis)

    def _check_emergency_resolved(self):
        priority_vehicle = self._priority_emergency()
        if priority_vehicle is None:
            self.state.mode = SystemMode.AUTOMATIC
            self.state.emergency_axis = None
            self._log("EMERGENCY_CLEARED", "All emergency vehicles cleared; returning to AUTOMATIC")
            return

        target_axis = priority_vehicle.direction.to_axis()
        if target_axis != self.state.emergency_axis:
            self.state.emergency_axis = target_axis
            self._log(
                "EMERGENCY_PREEMPTION",
                f"Emergency priority shifted to {target_axis.value}",
                priority_vehicle.direction.value
            )
            self._apply_emergency_preemption(target_axis)

    def handle_operator_command(self, command: str, direction: Optional[Direction] = None) -> Tuple[bool, str]:
        if self.state.mode == SystemMode.DEGRADED and command != "RESET_FAULT":
            return False, "System is in DEGRADED/FAIL_SAFE mode. Reset controller fault first."

        if command == "MANUAL_GREEN_REQUEST":
            if self.state.mode == SystemMode.EMERGENCY:
                return False, "Rejected: Active EMERGENCY preemption overrides MANUAL override."
            if not direction:
                return False, "Direction is required for MANUAL_GREEN_REQUEST"
            target_axis = direction.to_axis()
            self.state.mode = SystemMode.MANUAL
            self.state.manual_target_axis = target_axis
            self.state.manual_expires_at = time.time() + MANUAL_OVERRIDE_TIMEOUT
            self._log("MANUAL_OVERRIDE", f"Operator requested GREEN for {target_axis.value}", direction.value)

            if target_axis == Axis.NS and self.state.phase == PhaseState.EW_GREEN:
                self._transition_to(PhaseState.EW_YELLOW, YELLOW_DURATION)
            elif target_axis == Axis.EW and self.state.phase == PhaseState.NS_GREEN:
                self._transition_to(PhaseState.NS_YELLOW, YELLOW_DURATION)
            elif self.state.phase == PhaseState.ALL_RED:
                self._transition_to(PhaseState.NS_GREEN if target_axis == Axis.NS else PhaseState.EW_GREEN, MIN_GREEN_DURATION)
            return True, f"Manual override accepted for {target_axis.value}"

        elif command == "RETURN_TO_AUTOMATIC":
            if self.state.mode == SystemMode.EMERGENCY:
                return False, "Cannot return to automatic while EMERGENCY is active"
            self.state.mode = SystemMode.AUTOMATIC
            self.state.manual_target_axis = None
            self.state.manual_expires_at = None
            self._log("RETURN_TO_AUTOMATIC", "Operator returned junction to AUTOMATIC mode")
            return True, "Returned to AUTOMATIC mode"

        elif command == "RESET_FAULT":
            self.state.mode = SystemMode.AUTOMATIC
            self.state.controller_status = "ONLINE"
            self.state.controller_ack_deadline = None
            self._transition_to(PhaseState.ALL_RED, 0)
            self.state.actual_signals = dict(self.state.desired_signals)
            self._log("FAULT_RESET", "Operator cleared DEGRADED mode; junction reset to ALL_RED")
            return True, "System reset to SAFE ALL_RED state"

        return False, f"Unknown command: {command}"

    def compute_axis_score(self, axis: Axis, now: float) -> float:
        dirs = ["NORTH", "SOUTH"] if axis == Axis.NS else ["EAST", "WEST"]
        vehicles = [v for d in dirs for v in self.state.queues[d]]
        if not vehicles:
            return 0.0

        queue_size_score = len(vehicles) * 10
        max_priority = max(VEHICLE_PRIORITY_WEIGHTS[v.vehicle_type] for v in vehicles)
        max_wait = max(max(0.0, now - v.arrived_at) for v in vehicles)
        wait_score = max_wait * 2.0
        starvation_bonus = 500.0 if max_wait >= STARVATION_THRESHOLD else 0.0

        return queue_size_score + max_priority + wait_score + starvation_bonus

    def tick(self, now: Optional[float] = None):
        now = now or time.time()
        if self.state.mode == SystemMode.DEGRADED:
            return

        if self.state.mode == SystemMode.MANUAL and self.state.manual_expires_at and now >= self.state.manual_expires_at:
            self.state.mode = SystemMode.AUTOMATIC
            self.state.manual_target_axis = None
            self.state.manual_expires_at = None
            self._log("MANUAL_EXPIRED", "Manual override expired; reverted to AUTOMATIC")

        if self.state.phase_timer > 0:
            self.state.phase_timer -= 1
            if self.state.phase_timer > 0:
                return

        p = self.state.phase
        if p == PhaseState.NS_YELLOW:
            self._transition_to(PhaseState.ALL_RED_TO_EW, ALL_RED_DURATION)
        elif p == PhaseState.ALL_RED_TO_EW:
            target_axis = self.state.emergency_axis if self.state.mode == SystemMode.EMERGENCY else Axis.EW
            self._transition_to(
                PhaseState.NS_GREEN if target_axis == Axis.NS else PhaseState.EW_GREEN,
                MIN_GREEN_DURATION
            )
        elif p == PhaseState.EW_YELLOW:
            self._transition_to(PhaseState.ALL_RED_TO_NS, ALL_RED_DURATION)
        elif p == PhaseState.ALL_RED_TO_NS:
            target_axis = self.state.emergency_axis if self.state.mode == SystemMode.EMERGENCY else Axis.NS
            self._transition_to(
                PhaseState.NS_GREEN if target_axis == Axis.NS else PhaseState.EW_GREEN,
                MIN_GREEN_DURATION
            )
        elif p in (PhaseState.NS_GREEN, PhaseState.EW_GREEN, PhaseState.ALL_RED):
            self._decide_next_green(now)

    def _decide_next_green(self, now: float):
        desired_axis: Optional[Axis] = None

        if self.state.mode == SystemMode.EMERGENCY and self.state.emergency_axis:
            desired_axis = self.state.emergency_axis
        elif self.state.mode == SystemMode.MANUAL and self.state.manual_target_axis:
            desired_axis = self.state.manual_target_axis
        else:
            ns_score = self.compute_axis_score(Axis.NS, now)
            ew_score = self.compute_axis_score(Axis.EW, now)
            if ns_score == 0 and ew_score == 0:
                if self.state.phase != PhaseState.ALL_RED:
                    self._transition_to(PhaseState.ALL_RED, 0)
                return
            desired_axis = Axis.NS if ns_score >= ew_score else Axis.EW

        if self.state.phase == PhaseState.ALL_RED:
            self._transition_to(
                PhaseState.NS_GREEN if desired_axis == Axis.NS else PhaseState.EW_GREEN,
                MIN_GREEN_DURATION
            )
        elif self.state.phase == PhaseState.NS_GREEN and desired_axis == Axis.EW:
            self._transition_to(PhaseState.NS_YELLOW, YELLOW_DURATION)
        elif self.state.phase == PhaseState.EW_GREEN and desired_axis == Axis.NS:
            self._transition_to(PhaseState.EW_YELLOW, YELLOW_DURATION)
        else:
            self.state.phase_timer = MIN_GREEN_DURATION

