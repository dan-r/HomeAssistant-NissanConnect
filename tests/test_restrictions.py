import pytest
from freezegun import freeze_time
from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.nissan_connect.diagnostics import TO_REDACT, _vehicle_diagnostics
from custom_components.nissan_connect.kamereon import NCISession
from custom_components.nissan_connect.sensor import (
    AreaRestrictionSensor,
    CurfewSensor,
    SpeedLimitSensor,
)

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"

SPEED = {"id": "s1", "enable": True, "cyclic": "daily", "startDate": None, "endDate": None,
         "parameters": {"speedLimit": 100}}
CURFEW = {"id": "c1", "enable": True, "cyclic": "weekly",
          "parameters": {"beginTime": "19:38Z", "endTime": "05:00Z"}}
AREA = {"id": "a1", "enable": True, "cyclic": "daily",
        "parameters": {"radius": 500, "inclusive": True,
                       "latitude": 1.0, "longitude": 2.0, "address": "somewhere"}}


def _vehicle(requests_mock, service="884", state="ACTIVATED"):
    """A vehicle whose session is already authenticated."""
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI",
        "services": [{"id": service, "activationState": state}]}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def _restrictions(requests_mock, body):
    requests_mock.get(f"{BFF_BASE_URL}v1/cars/TEST-VIN/settings/gfc_restrictions", json=body)


# fetch_restrictions

def test_restrictions_are_read(requests_mock):
    vehicle = _vehicle(requests_mock)
    _restrictions(requests_mock, {
        "speedRestrictions": [SPEED], "curfewRestrictions": [CURFEW], "areaRestrictions": [AREA]})

    vehicle.fetch_restrictions()

    assert vehicle.restrictions == {
        "speedRestrictions": [SPEED], "curfewRestrictions": [CURFEW], "areaRestrictions": [AREA]}


def test_nothing_set_gives_empty_lists_and_not_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    _restrictions(requests_mock, {"speedRestrictions": [], "curfewRestrictions": None})

    vehicle.fetch_restrictions()

    assert vehicle.restrictions == {
        "speedRestrictions": [], "curfewRestrictions": [], "areaRestrictions": []}


def test_entries_that_are_not_objects_are_dropped(requests_mock):
    vehicle = _vehicle(requests_mock)
    _restrictions(requests_mock, {"speedRestrictions": [SPEED, "junk", None, 3]})

    vehicle.fetch_restrictions()

    assert vehicle.restrictions["speedRestrictions"] == [SPEED]


def test_an_error_body_raises_and_keeps_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    _restrictions(requests_mock, {"errors": [{"code": "403"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_restrictions()
    assert vehicle.restrictions is None


@pytest.mark.parametrize("service", ["98", "281", "282", "884", "893", "894"])
def test_any_of_the_limit_services_is_enough(requests_mock, service):
    vehicle = _vehicle(requests_mock, service)
    _restrictions(requests_mock, {"speedRestrictions": [SPEED]})

    vehicle.fetch_restrictions()

    assert vehicle.restrictions["speedRestrictions"] == [SPEED]


@pytest.mark.parametrize("service, state", [("282", "DEACTIVATED"), ("1", "ACTIVATED")])
def test_the_limits_are_not_requested_without_an_active_service(requests_mock, service, state):
    """That request would answer 403, and log a warning, on every update."""
    vehicle = _vehicle(requests_mock, service, state)
    before = requests_mock.call_count

    vehicle.fetch_restrictions()

    assert requests_mock.call_count == before
    assert vehicle.restrictions is None


def test_the_limits_are_left_out_of_the_diagnostics(requests_mock):
    """They hold the position and the address of the zones."""
    vehicle = _vehicle(requests_mock)
    _restrictions(requests_mock, {"areaRestrictions": [AREA]})
    vehicle.fetch_restrictions()

    data = async_redact_data(_vehicle_diagnostics(vehicle), TO_REDACT)

    assert data["restrictions"] == REDACTED
    assert "somewhere" not in str(data)


# entities

@pytest.fixture
def vehicle():
    class Vehicle:
        restrictions = None

    return Vehicle()


@pytest.fixture
def coordinator(hass):
    async def async_update_data():
        return {}

    return DataUpdateCoordinator(
        hass, None, config_entry=None, name="test", update_method=async_update_data)


async def test_speed_limit_is_the_lowest_one_that_is_on(vehicle, coordinator):
    vehicle.restrictions = {"speedRestrictions": [
        SPEED,
        {**SPEED, "id": "s2", "parameters": {"speedLimit": 80}},
        {**SPEED, "id": "s3", "enable": False, "parameters": {"speedLimit": 30}},
    ]}
    entity = SpeedLimitSensor(coordinator, vehicle)

    assert entity.native_value == 80
    assert [limit["speed_limit"] for limit in entity.extra_state_attributes["limits"]] == [100, 80, 30]


async def test_speed_limit_is_unknown_when_none_is_on(vehicle, coordinator):
    vehicle.restrictions = {"speedRestrictions": [{**SPEED, "enable": False}]}

    assert SpeedLimitSensor(coordinator, vehicle).native_value is None


async def test_speed_limit_ignores_values_that_are_not_numbers(vehicle, coordinator):
    vehicle.restrictions = {"speedRestrictions": [
        {**SPEED, "parameters": {"speedLimit": "fast"}}, {**SPEED, "parameters": {}}]}

    assert SpeedLimitSensor(coordinator, vehicle).native_value is None


async def test_curfew_is_shown_in_local_time(hass, vehicle, coordinator):
    await hass.config.async_set_time_zone("Europe/Rome")
    vehicle.restrictions = {"curfewRestrictions": [CURFEW]}
    entity = CurfewSensor(coordinator, vehicle)

    with freeze_time("2026-12-19 12:00:00"):
        assert entity.native_value == "20:38-06:00"
        assert entity.extra_state_attributes["curfews"][0]["begin"] == "20:38"


async def test_curfew_that_is_off_or_malformed_is_not_shown(vehicle, coordinator):
    vehicle.restrictions = {"curfewRestrictions": [
        {**CURFEW, "enable": False},
        {**CURFEW, "parameters": {"beginTime": "late", "endTime": None}}]}

    assert CurfewSensor(coordinator, vehicle).native_value is None


async def test_without_curfews_the_sensor_is_unknown(vehicle, coordinator):
    vehicle.restrictions = {"curfewRestrictions": []}

    assert CurfewSensor(coordinator, vehicle).native_value is None


async def test_area_limits_are_counted_when_on(vehicle, coordinator):
    vehicle.restrictions = {"areaRestrictions": [AREA, {**AREA, "enable": False}]}

    assert AreaRestrictionSensor(coordinator, vehicle).native_value == 1


async def test_no_area_limits_counts_zero(vehicle, coordinator):
    vehicle.restrictions = {"areaRestrictions": []}

    assert AreaRestrictionSensor(coordinator, vehicle).native_value == 0


async def test_area_attributes_do_not_expose_positions(vehicle, coordinator):
    vehicle.restrictions = {"areaRestrictions": [AREA]}
    attributes = AreaRestrictionSensor(coordinator, vehicle).extra_state_attributes

    zone = attributes["zones"][0]
    assert zone["radius_m"] == 500
    assert "somewhere" not in str(attributes)
    assert not {"latitude", "longitude", "address"} & set(zone)
