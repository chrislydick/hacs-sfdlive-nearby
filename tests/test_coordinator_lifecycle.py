"""Exercise the real integration classes with the synthetic HA contracts."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from test_response_validation import client, row


def setup(integration):
    coordinator = integration.coordinator.SfdLiveCoordinator(integration.hass, integration.entry)
    sensors = integration.sensor
    entities = [sensors.IncidentCountSensor(coordinator), sensors.UnitsSensor(coordinator),
                sensors.NearestIncidentSensor(coordinator), sensors.MostRecentIncidentSensor(coordinator),
                sensors.IncidentDetailSensor(coordinator, 0),
                integration.binary_sensor.ActiveIncidentBinarySensor(coordinator),
                integration.device_tracker.IncidentTracker(coordinator, 0)]
    return coordinator, entities


@pytest.mark.asyncio
async def test_failed_initial_refresh_is_retryable(integration):
    coordinator, entities = setup(integration)
    coordinator.client = client(integration, {})
    with pytest.raises(integration.ConfigEntryNotReady):
        await coordinator.async_config_entry_first_refresh()
    assert not coordinator.last_update_success and coordinator.data is None
    assert all(not entity.available for entity in entities)
    assert not integration.clock.timers
    coordinator.client = client(integration, {"data": []})
    await coordinator.async_config_entry_first_refresh()
    assert coordinator.last_update_success and entities[0].native_value == 0


@pytest.mark.asyncio
async def test_valid_failure_repeated_failure_recovery_and_clear(integration):
    coordinator, entities = setup(integration)
    count, units, nearest, recent, detail, binary, tracker = entities
    assert [entity._attr_unique_id for entity in entities] == [
        "synthetic_entry_nearby_active_incidents", "synthetic_entry_nearby_units",
        "synthetic_entry_nearest_incident", "synthetic_entry_most_recent_incident",
        "synthetic_entry_incident_detail_1", "synthetic_entry_active_incident_nearby",
        "synthetic_entry_incident_1"]
    transitions = []
    coordinator.async_add_listener(lambda: transitions.append(count.available))
    coordinator.client = client(integration, {"data": [row()]})
    await coordinator.async_config_entry_first_refresh()
    assert all(entity.available for entity in entities)
    assert count.native_value == 1 and units.native_value == 2 and binary.is_on is True
    assert tracker.latitude == 47.651 and tracker.longitude == -122.33
    assert count.extra_state_attributes["incidents"] and count.extra_state_attributes["generated_at"]
    last_good = coordinator.data
    old_timer = integration.clock.timers[-1]
    for response in ({}, {"data": None}, {"data": [row(latitude="bad")]}):
        coordinator.client = client(integration, response)
        await coordinator.async_refresh()
        assert not coordinator.last_update_success and coordinator.data is last_good
        assert all(not entity.available for entity in entities)
        assert count.native_value is units.native_value is binary.is_on is None
        assert nearest.native_value is recent.native_value is detail.native_value is None
        assert tracker.latitude is tracker.longitude is None and tracker.extra_state_attributes == {}
        assert count.extra_state_attributes["incidents"] == []
        assert count.extra_state_attributes["generated_at"] is None
        assert old_timer.cancelled
    coordinator.client = client(integration, {"data": [row(id="recovered", total_units_dispatched=7)]})
    await coordinator.async_refresh()
    assert all(entity.available for entity in entities)
    assert count.native_value == 1 and units.native_value == 7
    assert tracker.extra_state_attributes["id"] == "recovered"
    assert coordinator.data is not last_good
    coordinator.client = client(integration, {"data": []})
    await coordinator.async_refresh()
    assert count.available and units.available and binary.available
    assert count.native_value == units.native_value == 0 and binary.is_on is False
    assert nearest.native_value == recent.native_value == detail.native_value == "none"
    assert not tracker.available and tracker.latitude is tracker.longitude is None
    assert transitions == [True, False, True, True]


@pytest.mark.asyncio
async def test_unknown_units_does_not_clear_valid_incident(integration):
    coordinator, entities = setup(integration)
    coordinator.client = client(integration, {"data": [row(total_units_dispatched="bad", units_dispatched=None)]})
    await coordinator.async_refresh()
    count, units, _, _, _, binary, tracker = entities
    assert count.available and count.native_value == 1 and binary.is_on is True
    assert units.available and units.native_value is None
    assert units.extra_state_attributes == {"major_count": None, "unknown_unit_counts": 1}
    assert tracker.available


@pytest.mark.asyncio
async def test_expiry_notifies_without_poll_and_recovers(integration):
    coordinator, entities = setup(integration)
    count = entities[0]
    coordinator.client = client(integration, {"data": [row()]})
    notifications = []
    coordinator.async_add_listener(lambda: notifications.append(count.available))
    await coordinator.async_refresh()
    first_timer = integration.clock.timers[-1]
    assert first_timer.deadline == integration.clock.now + 132
    integration.clock.advance(60)
    await coordinator.async_refresh()
    assert first_timer.cancelled
    integration.clock.advance(131)
    assert count.available
    integration.clock.advance(1)
    assert not count.available and not coordinator.last_update_success
    assert "stale" in str(coordinator.last_exception)
    assert notifications == [True, True, False]
    await coordinator.async_refresh()
    assert count.available and notifications[-1] is True
    timer = integration.clock.timers[-1]
    await coordinator.async_shutdown()
    assert timer.cancelled and coordinator.stopped
    assert not coordinator.data_is_fresh


@pytest.mark.asyncio
async def test_shutdown_during_poll_does_not_rearm_timer(integration):
    coordinator, _ = setup(integration)
    started = asyncio.Event()
    complete = asyncio.Event()

    async def fetch():
        started.set()
        await complete.wait()
        return {"ok": True}

    coordinator.client.async_get_nearby_incidents = AsyncMock(side_effect=fetch)
    task = asyncio.create_task(coordinator.async_refresh())
    await started.wait()
    await coordinator.async_shutdown()
    complete.set()
    await task
    assert not integration.clock.timers and not coordinator.data_is_fresh
