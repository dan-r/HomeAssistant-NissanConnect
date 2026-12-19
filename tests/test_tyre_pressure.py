import datetime

import pytest
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.nissan_connect.binary_sensor import TyreWarningEntity
from custom_components.nissan_connect.kamereon import NCISession
from custom_components.nissan_connect.sensor import TyrePressureSensor

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"

TYRES = {
    "flPressure": 2520, "frPressure": 2610, "rlPressure": 2580, "rrPressure": 2460,
    "flStatus": 0, "frStatus": 0, "rlStatus": 0, "rrStatus": 0,
}


def _vehicle(requests_mock):
    """A vehicle whose session is already authenticated."""
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI", "canGeneration": "C1A_HS EVO"}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def _health(requests_mock, body):
    requests_mock.get(f"{BFF_BASE_URL}v1/cars/TEST-VIN/health-status", json=body)


# fetch_health_status

def test_tyre_pressures_are_read_in_millibar(requests_mock):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"tyrePressure": TYRES})

    vehicle.fetch_health_status()

    assert vehicle.tyre_pressures == {"fl": 2520, "fr": 2610, "rl": 2580, "rr": 2460}
    assert vehicle.tyre_warning is False


def test_the_request_carries_the_can_generation(requests_mock):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"tyrePressure": TYRES})

    vehicle.fetch_health_status()

    assert requests_mock.last_request.qs["cangen"] == ["c1a_hs evo"]


@pytest.mark.parametrize("wheel", ["fl", "fr", "rl", "rr"])
def test_a_status_on_any_wheel_raises_the_warning(requests_mock, wheel):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"tyrePressure": {**TYRES, wheel + "Status": 1}})

    vehicle.fetch_health_status()

    assert vehicle.tyre_warning is True


def test_a_report_without_tyres_leaves_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"maintenance": {}})

    vehicle.fetch_health_status()

    assert vehicle.tyre_pressures is None
    assert vehicle.tyre_warning is None


def test_the_time_of_the_report_is_parsed(requests_mock):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"tyrePressure": TYRES, "lastUpdateTime": "2026-12-18T11:41:09Z"})

    vehicle.fetch_health_status()

    assert vehicle.health_status_last_updated == datetime.datetime(
        2026, 12, 18, 11, 41, 9, tzinfo=datetime.timezone.utc)


def test_an_error_body_raises_and_keeps_the_values_unset(requests_mock):
    vehicle = _vehicle(requests_mock)
    _health(requests_mock, {"errors": [{"code": "403"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_health_status()
    assert vehicle.tyre_pressures is None


# entities

@pytest.fixture
def vehicle():
    class Vehicle:
        tyre_pressures = None
        tyre_warning = None

    return Vehicle()


@pytest.fixture
def coordinator(hass):
    async def async_update_data():
        return {}

    return DataUpdateCoordinator(
        hass, None, config_entry=None, name="test", update_method=async_update_data)


@pytest.mark.parametrize("wheel, expected", [
    ("fl", 2520), ("fr", 2610), ("rl", 2580), ("rr", 2460)])
async def test_tyre_pressure_sensor_reports_each_wheel(vehicle, coordinator, wheel, expected):
    vehicle.tyre_pressures = {"fl": 2520, "fr": 2610, "rl": 2580, "rr": 2460}
    entity = TyrePressureSensor(coordinator, vehicle, wheel)

    assert entity.native_value == expected
    assert entity.translation_key == "tyre_pressure_" + wheel


async def test_tyre_pressure_sensor_is_unknown_without_data(vehicle, coordinator):
    entity = TyrePressureSensor(coordinator, vehicle, "fl")

    assert entity.native_value is None


async def test_tyre_pressure_sensor_is_unknown_when_a_wheel_is_missing(vehicle, coordinator):
    vehicle.tyre_pressures = {"fl": 2520, "fr": None, "rl": 2580, "rr": 2460}

    assert TyrePressureSensor(coordinator, vehicle, "fr").native_value is None


@pytest.mark.parametrize("warning", [True, False, None])
async def test_tyre_warning_entity(vehicle, coordinator, warning):
    vehicle.tyre_warning = warning

    assert TyreWarningEntity(coordinator, vehicle).is_on is warning
