from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime, timezone


class Axis(str, Enum):
    NS = "NS"  # North-South
    EW = "EW"  # East-West


class Direction(str, Enum):
    NORTH = "NORTH"
    SOUTH = "SOUTH"
    EAST = "EAST"
    WEST = "WEST"

    def to_axis(self) -> Axis:
        return Axis.NS if self in (Direction.NORTH, Direction.SOUTH) else Axis.EW


class PhaseState(str, Enum):
    ALL_RED = "ALL_RED"
    NS_GREEN = "NS_GREEN"
    NS_YELLOW = "NS_YELLOW"
    ALL_RED_TO_EW = "ALL_RED_TO_EW"
    EW_GREEN = "EW_GREEN"
    EW_YELLOW = "EW_YELLOW"
    ALL_RED_TO_NS = "ALL_RED_TO_NS"
    DEGRADED = "DEGRADED"


class SystemMode(str, Enum):
    AUTOMATIC = "AUTOMATIC"
    MANUAL = "MANUAL"
    EMERGENCY = "EMERGENCY"
    DEGRADED = "DEGRADED"


class VehicleType(str, Enum):
    EMERGENCY = "EMERGENCY"
    TRUCK = "TRUCK"
    FORKLIFT = "FORKLIFT"
    EMPLOYEE_VEHICLE = "EMPLOYEE_VEHICLE"


VEHICLE_PRIORITY_WEIGHTS: Dict[VehicleType, int] = {
    VehicleType.EMERGENCY: 1000,
    VehicleType.TRUCK: 30,
    VehicleType.FORKLIFT: 20,
    VehicleType.EMPLOYEE_VEHICLE: 10,
}


@dataclass
class VehicleEntry:
    vehicle_id: str
    vehicle_type: VehicleType
    direction: Direction
    arrived_at: float


@dataclass
class JunctionState:
    junction_id: str
    name: str
    mode: SystemMode = SystemMode.AUTOMATIC
    phase: PhaseState = PhaseState.ALL_RED
    phase_timer: int = 0
    desired_signals: Dict[str, str] = field(default_factory=lambda: {
        "NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"
    })
    actual_signals: Dict[str, str] = field(default_factory=lambda: {
        "NORTH": "RED", "SOUTH": "RED", "EAST": "RED", "WEST": "RED"
    })
    controller_status: str = "ONLINE"
    controller_ack_deadline: Optional[float] = None
    queues: Dict[str, List[VehicleEntry]] = field(default_factory=lambda: {
        "NORTH": [], "SOUTH": [], "EAST": [], "WEST": []
    })
    last_sequence_no: Dict[str, int] = field(default_factory=dict)
    manual_target_axis: Optional[Axis] = None
    manual_expires_at: Optional[float] = None
    emergency_axis: Optional[Axis] = None
    last_green_axis: Optional[Axis] = None
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
