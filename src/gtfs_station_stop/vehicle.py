"""Representation of a Vehicle from vehicle positions update"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gtfs_station_stop.proto import transit_realtime


@dataclass(kw_only=True)
class Vehicle:
    """Vehicle Position Data"""

    trip_id: str
    route_id: str | None = None
    timestamp: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    bearing: float | None = None


def from_vehicle_position_message(
    feed_entity: transit_realtime.VehiclePosition,
) -> Vehicle:
    """Create from Feed Message"""
    return Vehicle(
        trip_id=feed_entity.trip.trip_id,
        route_id=feed_entity.trip.route_id,
        timestamp=feed_entity.timestamp,
        latitude=feed_entity.position.latitude,
        longitude=feed_entity.position.longitude,
        bearing=feed_entity.position.bearing,
    )
