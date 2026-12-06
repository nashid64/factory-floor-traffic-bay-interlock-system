from pydantic import BaseModel, Field
from typing import Literal, Optional
from domain.models import Direction, VehicleType


class TelemetryEventRequest(BaseModel):
    event_id: str = Field(..., min_length=1)
    junction_id: str = Field(default="junction-a", min_length=1)
    event_type: Literal["VEHICLE_ARRIVED", "VEHICLE_CLEARED"]
    direction: Direction
    vehicle_id: str = Field(..., min_length=1)
    vehicle_type: VehicleType
    sequence_no: int = Field(..., ge=0)
    timestamp: float = Field(..., gt=0)


class OperatorCommandRequest(BaseModel):
    command: Literal["MANUAL_GREEN_REQUEST", "RETURN_TO_AUTOMATIC", "RESET_FAULT"]
    direction: Optional[Direction] = None


class ControllerAckRequest(BaseModel):
    junction_id: str = Field(default="junction-a", min_length=1)
    status: Literal["ACK", "NACK", "OFFLINE", "DELAYED_ACK"]


class CreateJunctionRequest(BaseModel):
    junction_id: str = Field(..., min_length=2)
    name: str = Field(..., min_length=2)
