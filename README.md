# SFD Live Nearby

Home Assistant custom integration for nearby Seattle Fire Department incidents from [SFD Live](https://sfdlive.com/).

The integration polls active SFD incidents, filters them around a configured point, and exposes Home Assistant entities for dashboards and automations.

## Entities

- `binary_sensor.<name>_active_incident_nearby`
- `sensor.<name>_nearby_active_incidents`
- `sensor.<name>_nearby_units`
- `sensor.<name>_closest_incident`
- `sensor.<name>_most_recent_incident`
- `sensor.<name>_incident_1_details`
- `sensor.<name>_incident_2_details`
- `sensor.<name>_incident_3_details`
- `device_tracker.<name>_incident_1`
- `device_tracker.<name>_incident_2`
- `device_tracker.<name>_incident_3`

## Install with HACS

1. In Home Assistant, open HACS.
2. Open the three-dot menu and select **Custom repositories**.
3. Add this repository URL as type **Integration**.
4. Download **SFD Live Nearby**.
5. Restart Home Assistant.
6. Go to **Settings > Devices & services > Add integration**.
7. Search for **SFD Live Nearby**.

The setup form defaults to your Home Assistant home coordinates, a `0.5` mile radius, and a `60` second update interval.

## Dashboard

Add the `device_tracker.*_incident_*` entities to a Map card.

For quick readouts, add these sensors to an Entities card:

- Closest incident
- Most recent incident
- Incident 1/2/3 details

The incident detail sensors are sorted by distance. Each one exposes address, distance in miles, dispatch time, unit count, units, response type, SFD Live link, and Google Maps link as attributes.

Incident detail, closest, most recent, and active-alert sensors use dynamic icons based on the incident type:

- Fire/alarm/smoke/burn: `mdi:fire-truck`
- Medic/aid/ALS/BLS/injury: `mdi:ambulance`
- Vehicle incidents: `mdi:car-emergency`
- Rescue incidents: `mdi:lifebuoy`
- Hazmat/gas/CO: `mdi:biohazard`
- Police-style terms such as robbery/theft/assault: `mdi:shield-alert`

## Availability and data quality

- A successful response must be a JSON object with an explicit `data` list. An empty list, or a complete list with no active incidents in range, means zero nearby incidents. An error response, missing list, unknown active flag, or unlocatable active incident makes the refresh fail instead of asserting an all-clear. Inactive rows do not require coordinates.
- A failed initial fetch is retryable through Home Assistant. After setup, a failed refresh makes incident entities unavailable; the last good snapshot is retained internally but is not presented as current. A subsequent valid response (including an empty list) restores availability automatically.
- `generated_at` is the UTC time of the last successful local fetch and validation, not an upstream dispatch/feed timestamp. If no successful fetch arrives within two polling intervals plus the 12-second request timeout (132 seconds by default), a watchdog marks the data unavailable even without a completed refresh. It is cancelled on unload. A syntactically valid but frozen upstream feed cannot be detected without a trusted upstream freshness signal.
- Valid explicit nonnegative integer unit counts, including zero, take precedence. Otherwise a nonempty comma-separated dispatch list supplies a fallback count (duplicate tokens count once). If neither is usable, the incident stays visible but its unit count and the aggregate `total_units` and `major_count` are unknown. The count and units sensors expose `unknown_unit_counts` for the number of affected nearby incidents, including incidents beyond the visible slots.
- Existing entity unique IDs, translation keys, device identifiers, list/detail attribute names and valid-empty detail state (`none`) are retained. Map trackers with no incident in their slot are unavailable rather than showing a stale marker. Dashboard templates should handle `unavailable`/`unknown` separately from zero and must not coerce them to an all-clear.

## Notes

- SFD Live is unofficial and says its incident data is sourced from Seattle Open Data.
- Treat this integration as situational awareness, not as an emergency alerting system.
- The integration uses SFD Live's public web endpoint with browser-style request headers.

## Development

This repo follows the HACS custom integration structure:

```text
custom_components/sfdlive_nearby/
```

No additional runtime Python requirements are used by the integration.

Run the offline synthetic regression suite from the repository root:

```sh
python -m pip install -r requirements-test.txt
python -m pytest -q -W error tests
```

The tests use mocked HTTP responses and a deliberately minimal Home Assistant
coordinator/entity contract shim. They do not contact SFD Live, require a
running Home Assistant instance, or verify the actual Home Assistant state
machine, registry, or frontend rendering. A staging instance smoke test is
recommended before release.
