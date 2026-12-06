import time
from typing import Optional
from domain.models import JunctionState, PhaseState, SystemMode

ACK_TIMEOUT_SECONDS = 5


class SimulatedControllerAdapter:
    """Simulates physical PLC/signal hardware and enforces desired vs actual invariant."""

    def sync_signals(self, state: JunctionState, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        if state.mode == SystemMode.DEGRADED:
            return False

        if state.controller_status == "ONLINE":
            state.actual_signals = dict(state.desired_signals)
            state.controller_ack_deadline = None
            return True

        if state.controller_status == "DELAYED_ACK":
            if state.controller_ack_deadline is not None and now < state.controller_ack_deadline:
                return True
            self._enter_fail_safe(state, "ACK_TIMEOUT")
            return False

        self._enter_fail_safe(state)
        return False

    def apply_ack_simulation(self, state: JunctionState, status: str, now: Optional[float] = None) -> str:
        status = status.upper()
        if status == "ACK":
            state.controller_status = "ONLINE"
            state.controller_ack_deadline = None
            state.actual_signals = dict(state.desired_signals)
            return "Controller ACK: actual_signals synchronized with desired_signals"

        elif status == "DELAYED_ACK":
            state.controller_status = "DELAYED_ACK"
            state.controller_ack_deadline = (time.time() if now is None else now) + ACK_TIMEOUT_SECONDS
            return f"Controller DELAYED_ACK: waiting up to {ACK_TIMEOUT_SECONDS}s for ACK"

        elif status in ("NACK", "OFFLINE"):
            state.controller_status = status
            state.controller_ack_deadline = None
            self._enter_fail_safe(state)
            return f"Controller {status}: entered DEGRADED / FAIL_SAFE mode; all signals set to RED."

        return "Invalid controller status"

    @staticmethod
    def _enter_fail_safe(state: JunctionState, controller_status: Optional[str] = None):
        if controller_status:
            state.controller_status = controller_status
        state.controller_ack_deadline = None
        state.mode = SystemMode.DEGRADED
        state.phase = PhaseState.DEGRADED
        state.phase_timer = 0
        # Model the independent hardware safety relay forcing every signal red.
        all_red = {"NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"}
        state.desired_signals = dict(all_red)
        state.actual_signals = dict(all_red)
