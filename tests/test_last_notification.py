import datetime

import pytest
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.nissan_connect.kamereon import NCISession
from custom_components.nissan_connect.sensor import LastNotificationSensor

BFF_BASE_URL = "https://nci-bff-web-prod.apps.eu2.kamereon.io/bff-web/"
URL = f"{BFF_BASE_URL}v1/notifications/users/test-user/vehicles/TEST-VIN"


def _message(key, category, timestamp, status="READ", **extra):
    return {"notificationKey": key, "categoryKey": category, "status": status,
            "timestamp": timestamp, **extra}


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


def _notifications(requests_mock, messages):
    requests_mock.get(URL, json={"data": {"attributes": {"messages": messages}}})


# fetch_notifications_summary

def test_notifications_are_sorted_with_the_latest_first(requests_mock):
    vehicle = _vehicle(requests_mock)
    _notifications(requests_mock, [
        _message("a", "statusreminder", "2026-12-13T14:13:35.89Z"),
        _message("b", "SVT", "2026-12-16T17:13:55.12Z", status="UNREAD"),
        _message("c", "privacymode", "2026-12-01T09:57:10.55Z"),
    ])

    vehicle.fetch_notifications_summary()

    assert [n["key"] for n in vehicle.notifications] == ["b", "a", "c"]
    assert vehicle.notifications[0] == {
        "key": "b", "category": "SVT", "status": "UNREAD",
        "timestamp": "2026-12-16T17:13:55.12Z"}


def test_only_the_four_fields_are_kept(requests_mock):
    """The text of a notification can hold an address."""
    vehicle = _vehicle(requests_mock)
    _notifications(requests_mock, [_message(
        "a", "statusreminder", "2026-12-13T14:13:35Z",
        title="Parked at Some Street 1", body="Some Street 1", data={"address": "x"})])

    vehicle.fetch_notifications_summary()

    assert set(vehicle.notifications[0]) == {"key", "category", "status", "timestamp"}
    assert "Some Street" not in str(vehicle.notifications)


def test_messages_without_a_time_or_that_are_not_objects_are_dropped(requests_mock):
    vehicle = _vehicle(requests_mock)
    _notifications(requests_mock, [
        _message("a", "statusreminder", "2026-12-13T14:13:35Z"),
        _message("b", "statusreminder", None),
        "junk", None])

    vehicle.fetch_notifications_summary()

    assert [n["key"] for n in vehicle.notifications] == ["a"]


def test_no_messages_gives_an_empty_list(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(URL, json={"data": {"attributes": {}}})

    vehicle.fetch_notifications_summary()

    assert vehicle.notifications == []


def test_an_error_body_raises_and_keeps_them_unknown(requests_mock):
    vehicle = _vehicle(requests_mock)
    requests_mock.get(URL, json={"errors": [{"code": "403"}]})

    with pytest.raises(ValueError):
        vehicle.fetch_notifications_summary()
    assert vehicle.notifications is None


def test_the_request_has_no_query_parameters(requests_mock):
    """With a realm or language the server returned nothing."""
    vehicle = _vehicle(requests_mock)
    _notifications(requests_mock, [])

    vehicle.fetch_notifications_summary()

    assert requests_mock.last_request.query == ""


# entity

@pytest.fixture
def vehicle():
    class Vehicle:
        notifications = None

    return Vehicle()


@pytest.fixture
def coordinator(hass):
    async def async_update_data():
        return {}

    return DataUpdateCoordinator(
        hass, None, config_entry=None, name="test", update_method=async_update_data)


async def test_the_sensor_is_unknown_without_data(vehicle, coordinator):
    entity = LastNotificationSensor(coordinator, vehicle)

    assert entity.native_value is None
    assert entity.extra_state_attributes["key"] is None


async def test_the_sensor_is_unknown_with_an_empty_list(vehicle, coordinator):
    vehicle.notifications = []
    entity = LastNotificationSensor(coordinator, vehicle)

    assert entity.native_value is None
    assert entity.extra_state_attributes["recent"] == []


async def test_the_sensor_reports_the_latest_time_and_kind(vehicle, coordinator):
    vehicle.notifications = [
        {"key": "b", "category": "SVT", "status": "READ", "timestamp": "2026-12-16T17:13:55.12Z"},
        {"key": "a", "category": "statusreminder", "status": "READ", "timestamp": "2026-12-13T14:13:35Z"}]
    entity = LastNotificationSensor(coordinator, vehicle)

    assert entity.native_value == datetime.datetime(
        2026, 12, 16, 17, 13, 55, 120000, tzinfo=datetime.timezone.utc)
    attributes = entity.extra_state_attributes
    assert (attributes["key"], attributes["category"], attributes["status"]) == ("b", "SVT", "READ")
    assert len(attributes["recent"]) == 2


async def test_only_the_ten_latest_are_listed(vehicle, coordinator):
    vehicle.notifications = [
        {"key": str(i), "category": "c", "status": "READ", "timestamp": f"2026-12-{20 - i:02d}T10:00:00Z"}
        for i in range(15)]

    assert len(LastNotificationSensor(coordinator, vehicle).extra_state_attributes["recent"]) == 10


def test_the_list_is_not_recorded():
    assert "recent" in LastNotificationSensor._unrecorded_attributes
