import math
from dataclasses import dataclass

from app.schemas.discovery import DeliveryEstimate


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    for lat, lon in ((lat1, lon1), (lat2, lon2)):
        if (
            not isinstance(lat, (int, float))
            or not isinstance(lon, (int, float))
            or not math.isfinite(lat)
            or not math.isfinite(lon)
            or not (-90 <= lat <= 90 and -180 <= lon <= 180)
        ):
            raise ValueError("Invalid geographic coordinates")
    a = (
        math.sin(math.radians(lat2 - lat1) / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(min(1, max(0, a))))


@dataclass(frozen=True)
class Journey:
    straight_km: float
    road_km: float
    travel_minutes: int

    def estimate(self, prep: int) -> DeliveryEstimate:
        if prep < 0:
            raise ValueError("Negative preparation time")
        return DeliveryEstimate(
            straight_line_km=round(self.straight_km, 3),
            road_distance_km=round(self.road_km, 3),
            travel_minutes=self.travel_minutes,
            prep_minutes=prep,
            total_minutes=prep + self.travel_minutes,
        )


def journey(
    origin: tuple[float, float],
    destination: tuple[float, float],
    road_factor: float,
    speed_kmph: float,
) -> Journey:
    if not all(math.isfinite(x) and x > 0 for x in (road_factor, speed_kmph)):
        raise ValueError("Invalid delivery configuration")
    straight = haversine_km(*origin, *destination)
    road = straight * road_factor
    return Journey(straight, road, math.ceil(road / speed_kmph * 60))
