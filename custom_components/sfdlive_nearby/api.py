"""SFD Live API client and incident filtering."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import DEFAULT_URL

REQUEST_TIMEOUT_SECONDS = 12

REQUEST_HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Referer": "https://sfdlive.com/",
    "User-Agent": "HomeAssistant-SFDLiveNearby/0.1",
    "X-Requested-With": "XMLHttpRequest",
}


class SfdLiveError(Exception):
    """Raised when SFD Live data cannot be fetched or parsed."""


@dataclass(frozen=True)
class SfdLiveConfig:
    """Runtime configuration for incident filtering."""

    latitude: float
    longitude: float
    radius_mi: float
    max_incidents: int
    url: str = DEFAULT_URL


class SfdLiveClient:
    """Fetch and filter SFD Live incidents."""

    def __init__(self, session: ClientSession, config: SfdLiveConfig) -> None:
        self._session = session
        self._config = config

    async def async_get_nearby_incidents(self) -> dict[str, Any]:
        """Fetch incidents and return a Home Assistant friendly payload."""
        home_lat = _coordinate(self._config.latitude, 90)
        home_lon = _coordinate(self._config.longitude, 180)
        if home_lat is None or home_lon is None:
            raise SfdLiveError("Invalid configured SFD Live coordinates")
        if not math.isfinite(self._config.radius_mi) or self._config.radius_mi <= 0:
            raise SfdLiveError("Invalid configured SFD Live radius")
        response = await self._async_fetch()
        if not isinstance(response, dict):
            raise SfdLiveError("SFD Live response was not a JSON object")
        if response.get("ok") is False or response.get("success") is False or response.get("error"):
            raise SfdLiveError("SFD Live reported an error in its response")
        rows = response.get("data")
        if not isinstance(rows, list):
            raise SfdLiveError("SFD Live response did not contain a data list")

        nearby: list[dict[str, Any]] = []
        active_seen = 0
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise SfdLiveError(f"Invalid SFD Live incident at row {index}")
            active = _active_flag(row.get("active"))
            if active is None:
                raise SfdLiveError(f"Invalid active flag at row {index}")
            if not active:
                continue

            active_seen += 1
            lat = _coordinate(row.get("latitude"), 90)
            lon = _coordinate(row.get("longitude"), 180)
            if lat is None or lon is None or (lat == 0 and lon == 0):
                # An unlocatable active incident could be in range. A partial
                # snapshot cannot establish an all-clear or an accurate count.
                raise SfdLiveError(f"Invalid active incident coordinates at row {index}")

            distance_mi = _miles_between(
                home_lat,
                home_lon,
                lat,
                lon,
            )
            if distance_mi <= self._config.radius_mi:
                nearby.append(_clean_incident(row, distance_mi, lat, lon))

        nearby_by_distance = sorted(nearby, key=lambda item: item["distance_mi"])
        nearby_by_recency = sorted(nearby, key=_incident_datetime_key, reverse=True)
        exposed = nearby_by_distance[: max(self._config.max_incidents, 0)]
        closest = nearby_by_distance[0] if nearby_by_distance else None
        most_recent = nearby_by_recency[0] if nearby_by_recency else None

        unit_counts = [item["total_units"] for item in nearby]
        unknown_unit_counts = sum(count is None for count in unit_counts)
        known_unit_counts = [count for count in unit_counts if count is not None]
        meta = response.get("meta")

        return {
            "ok": True,
            "error": None,
            "active_count": len(nearby),
            "total_units": None if unknown_unit_counts else sum(known_unit_counts),
            "major_count": None if unknown_unit_counts else sum(
                count >= 5 for count in known_unit_counts
            ),
            "unknown_unit_counts": unknown_unit_counts,
            "nearest": closest,
            "closest": closest,
            "most_recent": most_recent,
            "incidents": exposed,
            "incidents_by_distance": exposed,
            "incidents_by_recency": nearby_by_recency[: max(self._config.max_incidents, 0)],
            "summary": _summary(len(nearby), self._config.radius_mi),
            "locations_summary": _locations_summary(exposed),
            "radius_mi": self._config.radius_mi,
            "home_lat": self._config.latitude,
            "home_lon": self._config.longitude,
            "active_seen_in_feed": active_seen,
            "feed_count": len(rows),
            "feed_meta": meta if isinstance(meta, dict) else {},
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_url": self._config.url,
        }

    async def _async_fetch(self) -> dict[str, Any]:
        try:
            async with self._session.get(
                self._config.url,
                headers=REQUEST_HEADERS,
                timeout=ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                response.raise_for_status()
                payload = await response.json(content_type=None)
        except (ClientError, TimeoutError) as exc:
            raise SfdLiveError(f"Unable to fetch SFD Live data: {exc}") from exc
        except ValueError as exc:
            # Includes malformed JSON and invalid response text encodings.
            raise SfdLiveError("SFD Live response could not be decoded as JSON") from exc

        if not isinstance(payload, dict):
            raise SfdLiveError("SFD Live response was not a JSON object")
        return payload


def _miles_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_mi = 3958.7613
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon / 2) ** 2
    )
    a = min(1.0, max(0.0, a))  # Guard against floating-point overshoot.
    return radius_mi * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _coordinate(value: Any, limit: int) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and -limit <= number <= limit else None


def _active_flag(value: Any) -> bool | None:
    # Accept the feed's existing boolean/0/1 representations, not arbitrary
    # truthy values. Unknown status cannot be treated as inactive.
    if isinstance(value, (bool, int, float, str)):
        if value in (True, 1, "1"):
            return True
        if value in (False, 0, "0"):
            return False
    return None


def _split_units(units: Any) -> list[str]:
    if not isinstance(units, str):
        return []
    return [unit.strip() for unit in units.split(",") if unit.strip()]


def _unit_count(value: Any, units: list[str]) -> int | None:
    """Use a nonnegative integral count or fall back to a dispatch list."""
    count = None
    if type(value) is int:
        count = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        count = int(value)
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        try:
            count = int(value.strip())
        except ValueError:
            pass
    if count is not None and count >= 0:
        return count  # Explicit zero is valid, not a missing value.
    # Duplicate dispatch tokens are not additional units. An empty/missing
    # list does not establish zero if the explicit count was invalid.
    return len({unit.upper() for unit in units}) if units else None


def _incident_datetime_key(incident: dict[str, Any]) -> str:
    value = incident.get("datetime")
    return str(value) if value is not None else ""


def _clean_incident(
    raw: dict[str, Any], distance_mi: float, lat: float, lon: float
) -> dict[str, Any]:
    incident_id = raw.get("id")
    label = raw.get("description_clean") or raw.get("type_clean") or raw.get("type") or "SFD incident"
    units = _split_units(raw.get("units_dispatched"))
    total_units = _unit_count(raw.get("total_units_dispatched"), units)

    distance_rounded = round(distance_mi, 3)
    address = raw.get("address")
    return {
        "id": incident_id,
        "incident_number": raw.get("incident_number"),
        "type": raw.get("type"),
        "label": label,
        "description": raw.get("description"),
        "description_clean": raw.get("description_clean"),
        "response_type": raw.get("response_type"),
        "response_mode": raw.get("response_mode"),
        "type_code": raw.get("type_code"),
        "icon": _incident_icon(raw),
        "address": address,
        "area": raw.get("area"),
        "battalion": raw.get("battalion"),
        "datetime": raw.get("datetime"),
        "latitude": lat,
        "longitude": lon,
        "distance_mi": distance_rounded,
        "location_display": _location_display(address, distance_rounded),
        "event_display": _event_display(label, address, distance_rounded),
        "total_units": total_units,
        "units": units,
        "units_dispatched": raw.get("units_dispatched"),
        "primary_unit": raw.get("primary_unit"),
        "unit_status": raw.get("unit_status") or {},
        "sfdlive_url": f"https://sfdlive.com/?id={incident_id}" if incident_id is not None else None,
        "map_url": f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
        if lat is not None and lon is not None
        else None,
    }


def _summary(active_count: int, radius_mi: float) -> str:
    if active_count:
        suffix = "s" if active_count != 1 else ""
        return f"{active_count} active SFD incident{suffix} within {radius_mi:g} mi"
    return f"No active SFD incidents within {radius_mi:g} mi"


def _incident_icon(raw: dict[str, Any]) -> str:
    response_type = str(raw.get("response_type") or "").upper()
    type_code = str(raw.get("type_code") or "").upper()
    original_code = str(raw.get("original_response_type_code") or "").upper()
    text = " ".join(
        str(raw.get(field) or "")
        for field in (
            "type",
            "description",
            "description_clean",
            "type_clean",
            "response_type",
            "type_code",
            "original_response_type_code",
        )
    ).lower()

    if any(term in text for term in ("robbery", "burglary", "theft", "assault", "police", "weapon", "shooting")):
        return "mdi:shield-alert"
    if any(term in text for term in ("mvi", "motor vehicle", "collision", "crash", "vehicle")):
        return "mdi:car-emergency"
    if response_type == "RESCUE" or "rescue" in text or "lock in" in text or "lock out" in text:
        return "mdi:lifebuoy"
    if any(term in text for term in ("hazmat", "hazard", "gas", "co detector", "carbon monoxide")):
        return "mdi:biohazard"
    if response_type in {"MEDIC", "AID"} or type_code.startswith("MED") or type_code == "AID":
        return "mdi:ambulance"
    if any(term in text for term in ("medic", "medical", "aid response", "als", "bls", "injury")):
        return "mdi:ambulance"
    if response_type == "FIRE" or "FIRE" in {type_code, original_code}:
        return "mdi:fire-truck"
    if any(term in text for term in ("fire", "alarm", "smoke", "burn", "dumpster")):
        return "mdi:fire-truck"
    return "mdi:map-marker-alert"


def _location_display(address: Any, distance_mi: float) -> str:
    if address:
        return f"{address} ({distance_mi:.2f} mi)"
    return f"Unknown location ({distance_mi:.2f} mi)"


def _event_display(label: str, address: Any, distance_mi: float) -> str:
    location = _location_display(address, distance_mi)
    return f"{label} at {location}"


def _locations_summary(incidents: list[dict[str, Any]]) -> str:
    if not incidents:
        return "No active SFD incidents in range"
    return "; ".join(str(incident.get("location_display")) for incident in incidents)
