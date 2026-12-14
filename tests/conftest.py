"""Isolated synthetic HA contracts; no live HA, network or real incident data.

The shim deliberately models only the public coordinator lifecycle used here.
It is not a substitute for testing against the actual Home Assistant runtime.
"""

import importlib
import sys
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace

import pytest


class UpdateFailed(Exception):
    pass


class ConfigEntryNotReady(Exception):
    pass


class ConfigEntry:
    entry_id = "synthetic_entry"
    title = "Synthetic SFD"
    options = {}
    data = {"latitude": 47.65, "longitude": -122.33, "radius_mi": 0.5,
            "max_incidents": 3, "scan_interval": 60}

    def __init__(self):
        self.unload_callbacks = []

    def async_on_unload(self, callback):
        self.unload_callbacks.append(callback)


class DataUpdateCoordinator:
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self, hass, logger, *, config_entry=None, name, update_interval):
        self.hass = hass
        self.config_entry = config_entry
        self.update_interval = update_interval
        self.data = None
        self.last_update_success = True
        self.last_exception = None
        self.listeners = []
        self.stopped = False
        if config_entry is not None:
            config_entry.async_on_unload(self.async_shutdown)

    def async_add_listener(self, listener):
        self.listeners.append(listener)

    def async_update_listeners(self):
        for listener in self.listeners:
            listener()

    def async_set_update_error(self, error):
        self.last_exception = error
        if self.last_update_success:
            self.last_update_success = False
            self.async_update_listeners()

    async def async_refresh(self):
        try:
            data = await self._async_update_data()
        except UpdateFailed as exc:
            self.async_set_update_error(exc)
        else:
            self.data = data
            self.last_exception = None
            self.last_update_success = True
            self.async_update_listeners()

    async def async_config_entry_first_refresh(self):
        await self.async_refresh()
        if not self.last_update_success:
            raise ConfigEntryNotReady from self.last_exception

    async def async_shutdown(self):
        self.stopped = True


class CoordinatorEntity:
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return self.coordinator.last_update_success


@dataclass
class SensorEntityDescription:
    key: str
    translation_key: str
    icon: str


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.timers = []

    def call_later(self, hass, delay, callback):
        timer = SimpleNamespace(deadline=self.now + delay, callback=callback,
                                cancelled=False)
        self.timers.append(timer)

        def cancel():
            timer.cancelled = True

        return cancel

    def advance(self, seconds):
        self.now += seconds
        for timer in list(self.timers):
            if not timer.cancelled and timer.deadline <= self.now:
                timer.cancelled = True
                timer.callback(None)


@pytest.fixture
def integration(monkeypatch):
    """Import the actual repository code with test-only HA contracts."""
    root = "custom_components.sfdlive_nearby"
    modules = {
        "homeassistant": {},
        "homeassistant.config_entries": {"ConfigEntry": ConfigEntry},
        "homeassistant.core": {"HomeAssistant": object, "callback": lambda f: f},
        "homeassistant.const": {"Platform": SimpleNamespace(SENSOR="sensor", BINARY_SENSOR="binary_sensor", DEVICE_TRACKER="device_tracker")},
        "homeassistant.helpers": {},
        "homeassistant.helpers.aiohttp_client": {"async_get_clientsession": lambda hass: hass.session},
        "homeassistant.helpers.update_coordinator": {"DataUpdateCoordinator": DataUpdateCoordinator, "CoordinatorEntity": CoordinatorEntity, "UpdateFailed": UpdateFailed},
        "homeassistant.helpers.event": {},
        "homeassistant.helpers.device_registry": {"DeviceInfo": dict},
        "homeassistant.helpers.entity_platform": {"AddEntitiesCallback": object},
        "homeassistant.components": {},
        "homeassistant.components.sensor": {"SensorEntity": type("SensorEntity", (), {}), "SensorEntityDescription": SensorEntityDescription},
        "homeassistant.components.binary_sensor": {"BinarySensorEntity": type("BinarySensorEntity", (), {}), "BinarySensorDeviceClass": SimpleNamespace(PROBLEM="problem")},
        "homeassistant.components.device_tracker": {},
        "homeassistant.components.device_tracker.config_entry": {"TrackerEntity": type("TrackerEntity", (), {})},
        "homeassistant.components.device_tracker.const": {"SourceType": SimpleNamespace(GPS="gps")},
    }
    clock = FakeClock()
    modules["homeassistant.helpers.event"]["async_call_later"] = clock.call_later
    for name, attrs in modules.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    for name in list(sys.modules):
        if name == root or name.startswith(root + "."):
            monkeypatch.delitem(sys.modules, name)
    loaded = SimpleNamespace(**{
        part: importlib.import_module(f"{root}.{part}")
        for part in ("api", "coordinator", "entity", "sensor", "binary_sensor", "device_tracker")
    })
    # Raising=False lets the same parser regression test run on the pinned baseline.
    monkeypatch.setattr(loaded.coordinator, "monotonic", lambda: clock.now, raising=False)
    loaded.clock = clock
    loaded.entry = ConfigEntry()
    loaded.hass = SimpleNamespace(session=None)
    loaded.UpdateFailed = UpdateFailed
    loaded.ConfigEntryNotReady = ConfigEntryNotReady
    yield loaded
    for name in list(sys.modules):
        if name == root or name.startswith(root + "."):
            sys.modules.pop(name, None)
