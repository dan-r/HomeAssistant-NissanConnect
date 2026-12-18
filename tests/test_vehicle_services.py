"""Capabilities advertised by Nissan's legacy and renumbered service catalogues."""
from unittest.mock import Mock

import pytest

from custom_components.nissan_connect.kamereon import Feature, Vehicle


def vehicle_with_services(*codes, **metadata):
    return Vehicle({
        "vin": "TEST", "modelName": "QASHQAI",
        "services": [{"id": code, "activationState": "ACTIVATED"} for code in codes],
        **metadata,
    }, "owner")


def test_remote_status_does_not_grant_controls():
    vehicle = vehicle_with_services(874, "886", 891)
    assert vehicle.can_read_location
    assert vehicle.can_read_hvac
    assert vehicle.can_read_lock_status
    assert Feature.DRIVING_JOURNEY_HISTORY in vehicle.features
    assert not set(vehicle.features).intersection({
        Feature.APP_DOOR_LOCKING, Feature.HORN_AND_LIGHTS,
        Feature.CLIMATE_ON_OFF, Feature.TEMPERATURE,
    })
    vehicle._post = Mock()
    vehicle.refresh_location()
    vehicle._post.assert_not_called()


def test_mixed_catalogue_resolves_each_feature_once():
    vehicle = vehicle_with_services(12, 874, 97, "883", 886, 2021, 235, 891)
    assert vehicle.can_read_location
    for feature in (Feature.LOCK_STATUS_CHECK, Feature.HORN_AND_LIGHTS, Feature.DRIVING_JOURNEY_HISTORY):
        assert vehicle.features.count(feature) == 1
    assert not vehicle.unknown_service_ids


@pytest.mark.parametrize("code", [97, 883])
def test_only_explicit_horn_services_enable_horn(code):
    assert Feature.HORN_AND_LIGHTS in vehicle_with_services(code).features


def test_inactive_and_unrecognised_services():
    vehicle = vehicle_with_services(services=[
        {"id": 886, "activationState": "EXPIRED"},
        {"id": "874", "activationState": "INACTIVE"},
        {"id": "private", "activationState": "ACTIVATED"},
        {"id": 420, "activationState": "ACTIVATED"},
        {"id": 891, "activationState": "ACTIVATED"},
    ])
    assert not vehicle.can_read_location
    assert not vehicle.can_read_hvac
    assert not vehicle.features
    assert vehicle.unknown_service_ids == ["420"]


@pytest.fixture
def gateway(monkeypatch):
    session = Mock(settings={"user_base_url": "https://users/", "car_adapter_base_url": "https://cars/"})
    monkeypatch.setattr(Vehicle, "session", session)
    return session.request


@pytest.mark.parametrize("unsupported", [Mock(status_code=404), Mock(status_code=200, **{
    "json.return_value": {"errors": [{"code": "501"}]},
})])
@pytest.mark.parametrize("generation,first,second", [
    ("GEN3", "v1", "v3"), ("C1A_HS EVO", "v3", "v1"),
])
def test_battery_version_fallback_and_cache(gateway, generation, first, second, unsupported):
    vehicle = vehicle_with_services(iceEvFlag="EV", canGeneration=generation)
    success = Mock(status_code=200)
    success.json.return_value = {"data": {"attributes": {"batteryLevel": 0, "rangeHvacOn": 0}}}
    gateway.side_effect = [unsupported, success, success]
    vehicle.fetch_battery_status()
    vehicle.fetch_battery_status()
    assert vehicle.battery_level == vehicle.range_hvac_on == 0
    assert [call.args[1].split("/")[3] for call in gateway.call_args_list] == [first, second, second]
    assert all(call.args[0] == "GET" for call in gateway.call_args_list)


@pytest.mark.parametrize("status", [403, 500])
def test_battery_error_on_ev_without_319_does_not_probe(gateway, status):
    vehicle = vehicle_with_services(iceEvFlag="EV", canGeneration="C1A_HS EVO")
    gateway.return_value.status_code = status
    gateway.return_value.json.return_value = {"errors": [{"code": "404"}]}
    with pytest.raises(ValueError):
        vehicle.fetch_battery_status()
    gateway.assert_called_once()
    assert vehicle._battery_version is None


@pytest.mark.parametrize("status,body", [
    (404, None), (501, None), (200, {"errors": [{"code": "501"}]}),
])
def test_unsupported_reads_are_cached_per_resource_and_car(gateway, status, body):
    vehicle = vehicle_with_services(875)
    gateway.return_value.status_code = status
    gateway.return_value.json.return_value = body
    vehicle.fetch_health_status()
    vehicle.fetch_health_status()
    vehicle.fetch_tyre_pressure()
    vehicle_with_services(18).fetch_health_status()
    assert [call.args[1].split("/")[-1] for call in gateway.call_args_list] == [
        "health-status", "pressure", "health-status",
    ]


def test_no_optional_requests_without_relevant_services(gateway):
    vehicle = vehicle_with_services(420, 319, modelCode="ZE2")
    vehicle.fetch_location()
    vehicle.fetch_hvac_status()
    vehicle.fetch_climate_timers()
    vehicle.fetch_lock_status()
    vehicle.fetch_health_status()
    vehicle.fetch_tyre_pressure()
    gateway.assert_not_called()


@pytest.mark.parametrize("status", [403, 503])
def test_optional_read_recovers_after_error(gateway, status):
    from requests import HTTPError

    vehicle = vehicle_with_services(886)
    gateway.return_value.status_code = status
    gateway.return_value.raise_for_status.side_effect = HTTPError()
    with pytest.raises(HTTPError):
        vehicle.fetch_hvac_status()
    gateway.return_value.raise_for_status.side_effect = None
    gateway.return_value.status_code = 200
    gateway.return_value.json.return_value = {"data": {"attributes": {
        "internalTemperature": 25, "hvacStatus": "off", "frontDefrostMode": 0,
    }}}
    vehicle.fetch_hvac_status()
    assert vehicle.internal_temperature == 25
    assert vehicle.hvac_status is False
    assert vehicle.hvac_equipment == {"frontDefrostMode": 0}
    assert gateway.call_count == 2


async def test_discovery_after_partial_setup_is_per_vehicle_and_idempotent(hass, gateway):
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
    from custom_components.nissan_connect import binary_sensor, sensor

    cars = {vin: vehicle_with_services(886, vin=vin) for vin in ("FIRST", "SECOND")}
    coordinator = DataUpdateCoordinator(hass, Mock(), config_entry=None, name="test")
    hass.data["nissan_connect"] = {"owner": {
        "vehicles": cars, "coordinator_fetch": coordinator, "coordinator_statistics": Mock(),
    }}
    config = Mock(data={"email": "owner"})
    entities = []

    def add(new, **kwargs):
        entities.extend(new)

    for platform in (sensor, binary_sensor):
        await platform.async_setup_entry(hass, config, add)
    initial = {e.translation_key for e in entities}
    assert "doors_locked" not in initial
    assert not initial.intersection({"abs_warning", "front_left_door", "climate_timer", "battery_level", "charging"})

    def fetch(method, url, **kwargs):
        assert method == "GET"
        data = {
            "lock-status": {"doorStatusFrontLeft": "open", "doorStatusFrontRight": "closed"},
            "pressure": {"frPressure": 2750},
            "health-status": {"malfunctionIndicatorLamps": {"absWarning": 0}},
            "hvac-settings": {"schedules": [{"id": "3", "activated": False}, {"id": None}]},
            "hvac-status": {"internalTemperature": 25, "hvacStatus": "off"},
            "battery-status": {"batteryLevel": 0, "chargeStatus": 0, "plugStatus": 0},
        }
        response = Mock(status_code=200)
        response.json.return_value = {"data": {"attributes": data[url.split("/")[-1]]}}
        return response

    gateway.side_effect = fetch
    for car in cars.values():
        car.fetch_lock_status()
        car.fetch_tyre_pressure()
        car.fetch_health_status()
        car.fetch_climate_timers()
        car.fetch_hvac_status()
        car.fetch_battery_status()
        coordinator.async_set_updated_data(True)
        coordinator.async_set_updated_data(True)

    for car in cars.values():
        added = [e for e in entities if e.vehicle is car and e.translation_key not in initial]
        assert len(added) == len({e.unique_id for e in added})
        found = {e.translation_key: e for e in added}
        assert "doors_locked" not in found
        assert found["climate_timer"].translation_placeholders == {"slot": "3"}
        assert found["climate_timer"].is_on is False
        assert found["front_right_tyre_pressure_raw"].native_value == 2.75
        assert found["abs_warning"].is_on is False
        assert found["any_door"].is_on is True
        assert found["climate_active"].is_on is False
        assert found["internal_temperature"].native_value == 25
        assert found["battery_level"].state == 0
        assert found["charging"].is_on is False
        assert found["plugged"].is_on is False
        assert "any_window" not in found
        assert "airbag_warning" not in found

    for call in config.async_on_unload.call_args_list:
        call.args[0]()
    count = len(entities)
    cars["FIRST"].warning_lamps["airbagWarning"] = 1
    coordinator.async_set_updated_data(True)
    assert len(entities) == count
