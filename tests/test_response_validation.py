"""Synthetic API regressions. No external HTTP or real incident records."""

from datetime import datetime, timezone
import json
import math
from unittest.mock import AsyncMock, MagicMock

from aiohttp import ClientConnectionError, ClientResponseError
import pytest


def row(**changes):
    return {"id": "synthetic-1", "active": 1, "latitude": 47.651,
            "longitude": -122.33, "type": "Fire", "address": "Synthetic address",
            "datetime": "2026-01-01T12:00:00Z", "units_dispatched": "E1,L2",
            "total_units_dispatched": 2, **changes}


def client(integration, payload=None, *, error=None, http_error=None, config=None):
    session = MagicMock()
    response = session.get.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock(side_effect=http_error)
    response.json = AsyncMock(return_value=payload, side_effect=error)
    cfg = config or integration.api.SfdLiveConfig(47.65, -122.33, 0.5, 1)
    return integration.api.SfdLiveClient(session, cfg)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, [], "html", {}, {"meta": {}},
    {"data": None}, {"data": {}}, {"data": ""}, {"data": 0},
    {"data": [], "success": False}, {"data": [], "ok": False},
    {"data": [], "error": "maintenance"}])
async def test_invalid_envelope_is_not_an_all_clear(integration, payload):
    with pytest.raises(integration.api.SfdLiveError):
        await client(integration, payload).async_get_nearby_incidents()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [json.JSONDecodeError("bad", "<html>", 0),
    UnicodeDecodeError("utf8", b"\xff", 0, 1, "bad"), TimeoutError(),
    ClientConnectionError("offline")])
async def test_fetch_failures_normalized(integration, error):
    with pytest.raises(integration.api.SfdLiveError) as failure:
        await client(integration, error=error).async_get_nearby_incidents()
    assert failure.value.__cause__ is error


@pytest.mark.asyncio
async def test_http_error(integration):
    error = ClientResponseError(MagicMock(), (), status=503)
    with pytest.raises(integration.api.SfdLiveError) as failure:
        await client(integration, http_error=error).async_get_nearby_incidents()
    assert failure.value.__cause__ is error


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [[], [row(active=0, latitude=None)],
    [row(active="0", longitude="bad")], [row(active=False)],
    [row(latitude=48.0)]])
async def test_genuine_empty_or_out_of_range(integration, rows):
    data = await client(integration, {"data": rows}).async_get_nearby_incidents()
    assert data["ok"] and data["error"] is None
    assert data["active_count"] == data["total_units"] == data["major_count"] == 0
    assert data["closest"] is data["nearest"] is data["most_recent"] is None
    assert data["incidents"] == data["incidents_by_distance"] == data["incidents_by_recency"] == []
    assert data["feed_count"] == len(rows)
    assert datetime.fromisoformat(data["generated_at"]).tzinfo == timezone.utc


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [None, [], "bad", {}, row(active=None),
    row(active="false"), row(active=2), row(active=[]), row(latitude=None),
    row(latitude="not numeric"), row(latitude="NaN"), row(longitude=math.inf),
    row(latitude=91), row(longitude=-181), row(latitude=True),
    row(latitude=0, longitude=0), row(latitude=10**400), row(longitude=[])])
async def test_malformed_rows_cannot_silently_disappear(integration, invalid):
    for rows in ([invalid], [row(), invalid]):
        with pytest.raises(integration.api.SfdLiveError):
            await client(integration, {"data": rows}).async_get_nearby_incidents()


@pytest.mark.asyncio
@pytest.mark.parametrize("value,units,expected", [
    (0, "E1,L2", 0), ("0", "E1,L2", 0), ("5", "", 5),
    (5.0, None, 5), (" 4 ", None, 4), (True, "E1,L2", 2),
    (-2, "E1,L2", 2), (1.5, "E1,L2", 2), ("bad", "E1,e1,L2", 2),
    (None, " E1 , L2, ", 2), (math.inf, "E1", 1), (math.nan, None, None),
    ({}, None, None), ("bad", "", None), (None, [], None),
    (False, None, None), ("-1", "", None)])
async def test_unit_counts(integration, value, units, expected):
    data = await client(integration, {"data": [row(total_units_dispatched=value,
        units_dispatched=units)]}).async_get_nearby_incidents()
    assert data["active_count"] == 1
    assert data["incidents"][0]["total_units"] == expected
    assert data["total_units"] == expected
    assert data["major_count"] == (None if expected is None else int(expected >= 5))
    assert data["unknown_unit_counts"] == int(expected is None)


@pytest.mark.asyncio
async def test_aggregate_includes_unexposed_incidents_and_preserves_attributes(integration):
    rows = [row(active="1", latitude="47.651", longitude="-122.33", total_units_dispatched=5),
            row(id="synthetic-2", active=True, latitude=47.652,
                datetime="2026-01-01T13:00:00Z", total_units_dispatched=2),
            row(id="far", latitude=48.0, total_units_dispatched="bad")]
    data = await client(integration, {"data": rows, "meta": {"example": True}}).async_get_nearby_incidents()
    assert data["active_count"] == 2 and data["total_units"] == 7 and data["major_count"] == 1
    assert data["active_seen_in_feed"] == 3 and data["feed_count"] == 3
    assert data["feed_meta"] == {"example": True}
    assert len(data["incidents"]) == len(data["incidents_by_recency"]) == 1
    assert data["closest"]["id"] == data["nearest"]["id"] == "synthetic-1"
    assert data["most_recent"]["id"] == "synthetic-2"
    assert data["incidents"][0]["latitude"] == 47.651
    assert data["incidents"][0]["icon"] == "mdi:fire-truck"
    assert set(data["incidents"][0]) == {"id", "incident_number", "type", "label",
        "description", "description_clean", "response_type", "response_mode", "type_code",
        "icon", "address", "area", "battalion", "datetime", "latitude", "longitude",
        "distance_mi", "location_display", "event_display", "total_units", "units",
        "units_dispatched", "primary_unit", "unit_status", "sfdlive_url", "map_url"}
    rows[1]["total_units_dispatched"] = None
    rows[1]["units_dispatched"] = None
    data = await client(integration, {"data": rows}).async_get_nearby_incidents()
    assert data["active_count"] == 2 and data["total_units"] is None and data["major_count"] is None
    assert data["unknown_unit_counts"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("lat,lon,radius", [(math.nan,-122.33,.5), (47.65,181,.5), (47.65,-122.33,math.inf), (47.65,-122.33,0)])
async def test_invalid_configuration(integration, lat, lon, radius):
    cfg = integration.api.SfdLiveConfig(lat, lon, radius, 1)
    with pytest.raises(integration.api.SfdLiveError):
        await client(integration, {"data": []}, config=cfg).async_get_nearby_incidents()


def test_antipodal_distance(integration):
    assert integration.api._miles_between(10, 20, -10, -160) == pytest.approx(math.pi * 3958.7613)
