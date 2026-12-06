import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from domain.models import Direction, PhaseState, SystemMode, VehicleType, JunctionState
from domain.engine import JunctionDomainEngine, SafetyInvariantViolation
from adapters.controller import ACK_TIMEOUT_SECONDS, SimulatedControllerAdapter
from adapters.database import SQLitePersistence


def test_no_conflicting_greens():
    state = JunctionState(junction_id="j-test", name="Test Junction")
    engine = JunctionDomainEngine(state)
    with pytest.raises(SafetyInvariantViolation):
        engine.validate_safety_invariants({"NORTH": "GREEN", "SOUTH": "RED", "EAST": "GREEN", "WEST": "RED"})


def test_forbid_direct_green_to_green():
    state = JunctionState(junction_id="j-test", name="Test Junction", phase=PhaseState.NS_GREEN)
    engine = JunctionDomainEngine(state)
    with pytest.raises(SafetyInvariantViolation):
        engine._transition_to(PhaseState.EW_GREEN, 6)


def test_mandatory_clearance_sequence():
    state = JunctionState(junction_id="j-test", name="Test Junction")
    engine = JunctionDomainEngine(state)
    now = time.time()

    # Truck arrives at North -> NS becomes GREEN
    engine.ingest_telemetry("VEHICLE_ARRIVED", "T1", VehicleType.TRUCK, Direction.NORTH, 1, now)
    engine.tick(now)
    assert state.phase == PhaseState.NS_GREEN

    # Emergency arrives at East -> Must go NS_YELLOW (5s) -> ALL_RED (2s) -> EW_GREEN
    engine.ingest_telemetry("VEHICLE_ARRIVED", "E1", VehicleType.EMERGENCY, Direction.EAST, 1, now + 1)
    assert state.phase == PhaseState.NS_YELLOW
    assert state.phase_timer == 5

    for _ in range(5):
        engine.tick(now + 2)
    assert state.phase == PhaseState.ALL_RED_TO_EW
    assert state.phase_timer == 2

    for _ in range(2):
        engine.tick(now + 8)
    assert state.phase == PhaseState.EW_GREEN


def test_queue_never_drops_below_zero_and_out_of_order():
    state = JunctionState(junction_id="j-test", name="Test Junction")
    engine = JunctionDomainEngine(state)
    now = time.time()

    ok, _ = engine.ingest_telemetry("VEHICLE_CLEARED", "V1", VehicleType.FORKLIFT, Direction.SOUTH, 1, now)
    assert not ok
    assert len(state.queues["SOUTH"]) == 0

    engine.ingest_telemetry("VEHICLE_ARRIVED", "V1", VehicleType.FORKLIFT, Direction.SOUTH, 5, now)
    ok_stale, _ = engine.ingest_telemetry("VEHICLE_CLEARED", "V1", VehicleType.FORKLIFT, Direction.SOUTH, 3, now + 1)
    assert not ok_stale
    assert len(state.queues["SOUTH"]) == 1


def test_oldest_opposing_emergency_keeps_priority_after_other_is_cleared():
    state = JunctionState(junction_id="j-test", name="Test Junction", phase=PhaseState.EW_GREEN)
    engine = JunctionDomainEngine(state)
    engine._transition_to(PhaseState.EW_GREEN, 6)

    engine.ingest_telemetry("VEHICLE_ARRIVED", "EMG-N", VehicleType.EMERGENCY, Direction.NORTH, 1, 100)
    engine.ingest_telemetry("VEHICLE_ARRIVED", "EMG-E", VehicleType.EMERGENCY, Direction.EAST, 1, 101)

    assert state.emergency_axis.value == "NS"

    engine.ingest_telemetry("VEHICLE_CLEARED", "EMG-E", VehicleType.EMERGENCY, Direction.EAST, 2, 102)

    assert state.mode == SystemMode.EMERGENCY
    assert state.emergency_axis.value == "NS"

    for _ in range(5):
        engine.tick(103)
    assert state.phase == PhaseState.ALL_RED_TO_NS

    for _ in range(2):
        engine.tick(104)
    assert state.phase == PhaseState.NS_GREEN


def test_stress_test_events_accept_after_client_reload_with_unique_vehicle_ids():
    state = JunctionState(junction_id="j-test", name="Test Junction")
    engine = JunctionDomainEngine(state)

    accepted_first, _ = engine.ingest_telemetry(
        "VEHICLE_ARRIVED", "TRK-STRESS-run-1", VehicleType.TRUCK, Direction.NORTH, 2, 100
    )
    assert accepted_first

    reloaded_engine = JunctionDomainEngine(state)
    accepted_after_reload, _ = reloaded_engine.ingest_telemetry(
        "VEHICLE_ARRIVED", "TRK-STRESS-run-2", VehicleType.TRUCK, Direction.NORTH, 2, 101
    )

    assert accepted_after_reload
    assert len(state.queues["NORTH"]) == 2


@pytest.mark.parametrize("status", ["NACK", "OFFLINE"])
def test_controller_fault_forces_actual_and_desired_signals_to_all_red(status):
    state = JunctionState(
        junction_id="j-test",
        name="Test Junction",
        phase=PhaseState.NS_GREEN,
        desired_signals={"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"},
        actual_signals={"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"},
    )
    adapter = SimulatedControllerAdapter()

    adapter.apply_ack_simulation(state, status, now=100)

    assert state.mode == SystemMode.DEGRADED
    assert state.phase == PhaseState.DEGRADED
    assert set(state.actual_signals.values()) == {"RED"}
    assert set(state.desired_signals.values()) == {"RED"}


def test_delayed_ack_enters_fail_safe_after_timeout():
    state = JunctionState(junction_id="j-test", name="Test Junction")
    adapter = SimulatedControllerAdapter()

    adapter.apply_ack_simulation(state, "DELAYED_ACK", now=100)
    assert state.controller_ack_deadline == 100 + ACK_TIMEOUT_SECONDS
    assert adapter.sync_signals(state, now=104)
    assert state.mode == SystemMode.AUTOMATIC

    assert not adapter.sync_signals(state, now=105)
    assert state.mode == SystemMode.DEGRADED
    assert state.controller_status == "ACK_TIMEOUT"
    assert set(state.actual_signals.values()) == {"RED"}


def test_delayed_ack_deadline_survives_restart(tmp_path):
    state = JunctionState(junction_id="j-test", name="Test Junction")
    adapter = SimulatedControllerAdapter()
    adapter.apply_ack_simulation(state, "DELAYED_ACK", now=100)
    db = SQLitePersistence(str(tmp_path / "junctions.sqlite"))
    db.save_junction(state)

    recovered_state = db.load_all_junctions()["j-test"]

    assert recovered_state.controller_ack_deadline == 100 + ACK_TIMEOUT_SECONDS
    assert not adapter.sync_signals(recovered_state, now=105)
    assert recovered_state.mode == SystemMode.DEGRADED


def test_event_id_claim_is_atomic_across_junctions(tmp_path):
    db = SQLitePersistence(str(tmp_path / "events.sqlite"))

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda junction_id: db.try_mark_event_processed("same-event", junction_id, 100),
            ("junction-a", "junction-b")
        ))

    assert sorted(results) == [False, True]
