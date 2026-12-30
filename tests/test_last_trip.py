"""End time and distance of the latest trip, from the list of single trips.

The payload shape is copied from a real 2021 Qashqai (EU), with made up values.
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfLength

from custom_components.nissan_connect.const import DATA_COORDINATOR_FETCH, DATA_COORDINATOR_STATISTICS, DATA_VEHICLES, DOMAIN
from custom_components.nissan_connect.kamereon import NCISession
from custom_components.nissan_connect.sensor import LastTripDistanceSensor, async_setup_entry

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"
CAR_BASE_URL = (
    "https://alliance-platform-caradapter-prod.apps.eu2.kamereon.io/car-adapter/"
)
USER_URL = (
    "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
    "user-adapter/v1/users/current"
)
TRIPS_URL = f"{CAR_BASE_URL}v1/cars/TEST-VIN/trips"
DRIVING_JOURNEY_HISTORY = 235
KEYS = {"last_trip_end", "last_trip_distance"}


def _trips(*journeys):
    return {"data": {"type": "Car", "id": "TEST-VIN", "attributes": {
        "journeys": [{"endDate": end, "distance": distance} for end, distance in journeys]}}}


def _vehicle(requests_mock, services=(DRIVING_JOURNEY_HISTORY,)):
    """A vehicle whose session is already authenticated."""
    requests_mock.get(USER_URL, json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI",
        "services": [{"id": s, "activationState": "ACTIVATED"} for s in services],
    }]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer",
        "expires_in": 1800,
    })
    return session.fetch_vehicles()[0]


def _requests(requests_mock):
    return [r for r in requests_mock.request_history if r.path.endswith("/trips")]


def test_latest_trip_is_found_in_an_unsorted_list(requests_mock, freezer):
    freezer.move_to("2026-03-05 12:00:00+00:00")
    vehicle = _vehicle(requests_mock)
    requests_mock.get(TRIPS_URL, json=_trips(
        ("2026-03-03T17:00:00Z", 12.5), ("2026-03-05T08:30:15Z", 7.25), ("2026-03-04T09:00:00Z", 40.0)))

    vehicle.fetch_last_trip()

    assert vehicle.last_trip_end == datetime(2026, 3, 5, 8, 30, 15, tzinfo=timezone.utc)
    assert vehicle.last_trip_distance == 7.25
    # The dates go without dashes, and cover the last ten days
    assert _requests(requests_mock)[0].qs == {"start": ["20260223"], "end": ["20260305"]}


def test_no_trips_in_the_period_keeps_the_latest_known(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(TRIPS_URL, json=_trips())
    vehicle.fetch_last_trip()
    assert vehicle.has_trip_list is True
    assert vehicle.last_trip_end is None
    assert vehicle.last_trip_distance is None

    requests_mock.get(TRIPS_URL, json=_trips(("2026-03-05T08:30:15Z", 7.25)))
    vehicle.fetch_last_trip()
    requests_mock.get(TRIPS_URL, json=_trips())
    vehicle.fetch_last_trip()
    assert vehicle.last_trip_distance == 7.25


def test_car_without_the_service_is_not_asked(requests_mock):
    vehicle = _vehicle(requests_mock, services=())
    vehicle.fetch_last_trip()
    assert _requests(requests_mock) == []


@pytest.mark.parametrize("status", [404, 501])
def test_car_without_the_endpoint_is_asked_once(requests_mock, status):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(TRIPS_URL, status_code=status, json={"status": status})

    vehicle.fetch_last_trip()
    vehicle.fetch_last_trip()

    assert len(_requests(requests_mock)) == 1
    assert vehicle.has_trip_list is False


def test_forbidden_is_not_a_warning_and_is_asked_again(requests_mock, caplog):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(TRIPS_URL, status_code=403, json={"errors": [{"code": "403"}]})
    vehicle.fetch_last_trip()
    assert vehicle.has_trip_list is False
    assert not [r for r in caplog.records if r.levelname == "WARNING"]

    requests_mock.get(TRIPS_URL, json=_trips(("2026-03-05T08:30:15Z", 7.25)))
    vehicle.fetch_last_trip()
    assert vehicle.last_trip_distance == 7.25


def test_other_errors_do_not_stop_the_rest_and_are_tried_again(requests_mock, monkeypatch):
    vehicle = _vehicle(requests_mock)
    for name in ("fetch_battery_status", "fetch_cockpit", "fetch_location",
                 "fetch_hvac_status", "fetch_lock_status"):
        monkeypatch.setattr(vehicle, name, lambda: None)
    requests_mock.get(TRIPS_URL, status_code=500, json={})

    vehicle.fetch_all()
    assert vehicle.has_trip_list is False

    requests_mock.get(TRIPS_URL, json=_trips(("2026-03-05T08:30:15Z", 7.25)))
    vehicle.fetch_all()
    assert vehicle.last_trip_distance == 7.25


@pytest.mark.parametrize("answered", [True, False])
async def test_entities_only_when_the_car_lists_trips(answered):
    vehicle = MagicMock(has_trip_list=answered, features=[])
    hass = MagicMock(data={DOMAIN: {"account": {
        DATA_VEHICLES: {"VIN": vehicle},
        DATA_COORDINATOR_FETCH: MagicMock(), DATA_COORDINATOR_STATISTICS: MagicMock()}}})
    add_entities = MagicMock()

    await async_setup_entry(hass, MagicMock(data={"email": "account"}), add_entities)

    keys = {e._attr_translation_key for e in add_entities.call_args[0][0]}
    assert keys & KEYS == (KEYS if answered else set())


@pytest.mark.parametrize("imperial, unit", [(False, None), (True, UnitOfLength.MILES)])
def test_distance_sensor(imperial, unit):
    sensor = LastTripDistanceSensor(MagicMock(), MagicMock(last_trip_distance=7.25), imperial)
    assert sensor.native_value == 7.25
    assert sensor.device_class == SensorDeviceClass.DISTANCE
    assert sensor.native_unit_of_measurement == UnitOfLength.KILOMETERS
    assert getattr(sensor, "_attr_suggested_unit_of_measurement", None) == unit
