from unittest.mock import patch

import pytest
import requests
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from requests_mock import ANY

from custom_components.nissan_connect.binary_sensor import (
    EngineHoodEntity,
    WarningLampsEntity,
)
from custom_components.nissan_connect.kamereon import NCISession

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"
CAR_BASE_URL = (
    "https://alliance-platform-caradapter-prod.apps.eu2.kamereon.io/car-adapter/"
)

LAMPS = {
    "airbagWarning": 0,
    "absWarning": 0,
    "oilPressureWarning": 0,
    "oilPressureSwitch": 1,
}


def _vehicle(requests_mock, services=()):
    """A vehicle whose session is already authenticated."""
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI", "canGeneration": "C1A_HS EVO",
        "services": [{"id": s, "activationState": "ACTIVATED"} for s in services]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def _health_url():
    return f"{BFF_BASE_URL}v1/cars/TEST-VIN/health-status"


# fetch_warning_lamps

def test_lamps_are_read_from_the_health_status(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(_health_url(), json={"malfunctionIndicatorLamps": LAMPS})

    vehicle.fetch_warning_lamps()

    assert vehicle.warning_lamps == LAMPS
    assert requests_mock.last_request.qs["cangen"] == ["c1a_hs evo"]


def test_lamp_values_that_are_not_numbers_are_dropped(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(_health_url(), json={"malfunctionIndicatorLamps": {
        "absWarning": 1, "bogus": "on", "other": None, "flag": [1]}})

    vehicle.fetch_warning_lamps()

    assert vehicle.warning_lamps == {"absWarning": 1}


def test_a_report_without_lamps_leaves_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(_health_url(), json={"maintenance": {}})

    vehicle.fetch_warning_lamps()

    assert vehicle.warning_lamps is None


def test_an_error_body_raises(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(_health_url(), json={"errors": [{"code": "403"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_warning_lamps()
    assert vehicle.warning_lamps is None


def test_a_failing_lamps_request_does_not_stop_the_other_data(requests_mock, caplog):
    """A car without this report must still get its lock status."""
    vehicle = _vehicle(requests_mock, services=["2021"])
    vehicle._battery_status_supported = False  # a petrol car, not under test
    # The other fetches of the loop are not under test: let them fail
    requests_mock.register_uri(
        ANY, ANY, exc=requests.ConnectionError("down"))
    requests_mock.get(_health_url(), json={"errors": [{"code": "403"}]})
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/lock-status", json={"data": {
        "attributes": {"lockStatus": "locked", "engineHoodStatus": "closed",
                       "lastUpdateTime": "2026-12-19T09:28:47Z"}}})

    with patch("custom_components.nissan_connect.kamereon.kamereon.time.sleep"):
        vehicle.fetch_all()

    assert vehicle.warning_lamps is None
    assert vehicle.engine_hood == "closed"
    ours = "\n".join(r.getMessage() for r in caplog.records
                     if r.name.startswith("custom_components.nissan_connect"))
    assert "fetch_warning_lamps failed for #VIN" in ours
    assert "TEST-VIN" not in ours


# engine hood

def test_engine_hood_is_read_from_the_lock_status(requests_mock):
    vehicle = _vehicle(requests_mock, services=["2021"])
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/lock-status", json={"data": {
        "attributes": {"lockStatus": "locked", "engineHoodStatus": "open",
                       "lastUpdateTime": "2026-12-19T09:28:47Z"}}})

    vehicle.fetch_lock_status()

    assert vehicle.engine_hood == "open"


def test_engine_hood_is_unknown_when_the_car_does_not_report_it(requests_mock):
    vehicle = _vehicle(requests_mock, services=["2021"])
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/lock-status", json={"data": {
        "attributes": {"lockStatus": "locked",
                       "lastUpdateTime": "2026-12-19T09:28:47Z"}}})

    vehicle.fetch_lock_status()

    assert vehicle.engine_hood is None


# entities

@pytest.fixture
def vehicle():
    class Vehicle:
        warning_lamps = None
        engine_hood = None

    return Vehicle()


@pytest.fixture
def coordinator(hass):
    async def async_update_data():
        return {}

    return DataUpdateCoordinator(
        hass, None, config_entry=None, name="test", update_method=async_update_data)


async def test_warning_lamps_entity_is_unknown_without_data(vehicle, coordinator):
    entity = WarningLampsEntity(coordinator, vehicle)

    assert entity.is_on is None


async def test_warning_lamps_entity_is_off_when_every_lamp_is_off(vehicle, coordinator):
    vehicle.warning_lamps = {"absWarning": 0, "airbagWarning": 0}
    entity = WarningLampsEntity(coordinator, vehicle)

    assert entity.is_on is False
    assert entity.extra_state_attributes["active"] == []


async def test_warning_lamps_entity_lists_the_lamps_that_are_on(vehicle, coordinator):
    vehicle.warning_lamps = {"airbagWarning": 0, "brakeFluidWarning": 1, "absWarning": 1}
    entity = WarningLampsEntity(coordinator, vehicle)

    assert entity.is_on is True
    assert entity.extra_state_attributes["active"] == ["absWarning", "brakeFluidWarning"]
    assert entity.extra_state_attributes["lamps"] == vehicle.warning_lamps


async def test_oil_pressure_switch_is_not_a_warning(vehicle, coordinator):
    vehicle.warning_lamps = dict(LAMPS)
    entity = WarningLampsEntity(coordinator, vehicle)

    assert entity.is_on is False
    assert entity.extra_state_attributes["lamps"]["oilPressureSwitch"] == 1


@pytest.mark.parametrize("hood, expected", [
    ("open", True),
    ("closed", False),
    (None, None),
    ("invalid", None),
])
async def test_engine_hood_entity(vehicle, coordinator, hood, expected):
    vehicle.engine_hood = hood
    entity = EngineHoodEntity(coordinator, vehicle)

    assert entity.is_on is expected
