import pytest
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.nissan_connect.binary_sensor import DoorLockEntity, WindowEntity
from custom_components.nissan_connect.kamereon import NCISession
from custom_components.nissan_connect.sensor import EngineOilRangeSensor

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"
CAR_BASE_URL = (
    "https://alliance-platform-caradapter-prod.apps.eu2.kamereon.io/car-adapter/"
)

LOCK_ATTRIBUTES = {
    "windowStatusFrontLeft": "closed", "windowStatusFrontRight": "closed",
    "windowStatusRearLeft": "closed", "windowStatusRearRight": "closed",
    "sunroofStatus": "invalid",
    "doorLockStatusDriver": "locked", "doorLockStatusPassenger": "locked",
    "doorLockStatusRearLeft": "locked", "doorLockStatusRearRight": "locked",
    "trunkLockStatus": "locked",
}


def _vehicle(requests_mock):
    """A vehicle whose session is already authenticated."""
    requests_mock.get(
        "https://alliance-platform-usersadapter-prod.apps.eu2.kamereon.io/"
        "user-adapter/v1/users/current",
        json={"userId": "test-user"})
    requests_mock.get(f"{BFF_BASE_URL}v5/users/test-user/cars", json={"data": [{
        "vin": "test-vin", "modelName": "QASHQAI"}]})
    session = NCISession(region="EU")
    session._install_kamereon_token({
        "access_token": "kamereon-access-token",
        "token_type": "Bearer", "expires_in": 1800})
    return session.fetch_vehicles()[0]


def _status(requests_mock, attributes):
    requests_mock.get(
        f"{BFF_BASE_URL}v1/cars/TEST-VIN/vehicle-status",
        json={"lockStatus": {"attributes": attributes}})


# fetch_vehicle_status

def test_windows_and_locks_are_read(requests_mock):
    vehicle = _vehicle(requests_mock)
    _status(requests_mock, {**LOCK_ATTRIBUTES, "windowStatusRearRight": "open",
                            "doorLockStatusDriver": "unlocked"})

    vehicle.fetch_vehicle_status()

    assert vehicle.windows == {"fl": "closed", "fr": "closed", "rl": "closed", "rr": "open"}
    assert vehicle.door_locks == {
        "driver": "unlocked", "passenger": "locked", "rear_left": "locked",
        "rear_right": "locked", "trunk": "locked"}


def test_values_the_car_does_not_support_are_left_out(requests_mock):
    vehicle = _vehicle(requests_mock)
    _status(requests_mock, {
        "windowStatusFrontLeft": "closed", "windowStatusFrontRight": "invalid",
        "doorLockStatusDriver": "locked", "doorLockStatusPassenger": "invalid",
        "trunkLockStatus": None})

    vehicle.fetch_vehicle_status()

    assert vehicle.windows == {"fl": "closed"}
    assert vehicle.door_locks == {"driver": "locked"}


def test_a_status_without_any_supported_value_leaves_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    _status(requests_mock, {"sunroofStatus": "invalid", "windowStatusFrontLeft": "invalid"})

    vehicle.fetch_vehicle_status()

    assert vehicle.windows is None
    assert vehicle.door_locks is None


def test_a_status_without_a_lock_part_leaves_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{BFF_BASE_URL}v1/cars/TEST-VIN/vehicle-status", json={})

    vehicle.fetch_vehicle_status()

    assert vehicle.windows is None
    assert vehicle.door_locks is None


def test_an_error_body_raises(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(
        f"{BFF_BASE_URL}v1/cars/TEST-VIN/vehicle-status", json={"errors": [{"code": "403"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_vehicle_status()
    assert vehicle.windows is None


# engine oil range

def test_engine_oil_range_is_read_from_the_cockpit(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"totalMileage": 1000.0, "engineOilDrainingRange": 18575}}})

    vehicle.fetch_cockpit()

    assert vehicle.engine_oil_range == 18575


def test_engine_oil_range_is_unknown_when_the_cockpit_lacks_it(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(f"{CAR_BASE_URL}v1/cars/TEST-VIN/cockpit", json={"data": {
        "attributes": {"totalMileage": 1000.0}}})

    vehicle.fetch_cockpit()

    assert vehicle.engine_oil_range is None


# entities

@pytest.fixture
def vehicle():
    class Vehicle:
        windows = None
        door_locks = None
        engine_oil_range = None

    return Vehicle()


@pytest.fixture
def coordinator(hass):
    async def async_update_data():
        return {}

    return DataUpdateCoordinator(
        hass, None, config_entry=None, name="test", update_method=async_update_data)


@pytest.mark.parametrize("status, expected", [
    ("open", True), ("closed", False), (None, None), ("invalid", False)])
async def test_window_entity(vehicle, coordinator, status, expected):
    vehicle.windows = {"fl": status} if status else None
    entity = WindowEntity(coordinator, vehicle, "fl")

    assert entity.is_on is expected
    assert entity.translation_key == "window_fl"


async def test_window_entity_is_unknown_for_a_missing_window(vehicle, coordinator):
    vehicle.windows = {"fl": "closed"}

    assert WindowEntity(coordinator, vehicle, "rr").is_on is None


@pytest.mark.parametrize("status, expected", [
    ("unlocked", True), ("locked", False), (None, None)])
async def test_door_lock_entity_is_on_when_unlocked(vehicle, coordinator, status, expected):
    vehicle.door_locks = {"driver": status} if status else None
    entity = DoorLockEntity(coordinator, vehicle, "driver")

    assert entity.is_on is expected
    assert entity.translation_key == "door_lock_driver"


async def test_engine_oil_range_sensor(vehicle, coordinator):
    entity = EngineOilRangeSensor(coordinator, vehicle, imperial_distance=False)
    assert entity.native_value is None

    vehicle.engine_oil_range = 18575
    assert entity.native_value == 18575


async def test_engine_oil_range_sensor_honours_imperial(vehicle, coordinator):
    entity = EngineOilRangeSensor(coordinator, vehicle, imperial_distance=True)

    assert entity.suggested_unit_of_measurement == "mi"
