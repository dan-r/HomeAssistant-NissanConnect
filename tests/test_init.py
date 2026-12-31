from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers.service import async_get_all_descriptions

from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.nissan_connect import (
    async_migrate_entry,
    async_remove_entry,
    async_setup,
    async_setup_entry,
    async_update_listener,
)
from custom_components.nissan_connect.const import (
    CONFIG_VERSION,
    DATA_COORDINATOR_FETCH,
    DATA_COORDINATOR_POLL,
    DATA_COORDINATOR_STATISTICS,
    DATA_VEHICLES,
    DOMAIN,
)
from custom_components.nissan_connect.coordinator import StatisticsCoordinator
from custom_components.nissan_connect.kamereon import Feature, NissanAuthError
from custom_components.nissan_connect.sensor import StatisticSensor
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def test_setup_entry_raises_auth_failed_for_invalid_credentials(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="test@example.com",
        data={
            "email": "test@example.com",
            "password": "wrong-password",
            "region": "EU",
        },
    )
    entry.add_to_hass(hass)
    login_error = NissanAuthError("Invalid credentials")

    with patch("custom_components.nissan_connect.NCISession") as mock_session:
        mock_session.return_value.login.side_effect = login_error
        with pytest.raises(ConfigEntryAuthFailed) as error_info:
            await async_setup_entry(hass, entry)

    assert error_info.value.__cause__ is login_error


async def test_setup_entry_retries_transient_login_failure(hass, caplog):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="test@example.com",
        data={
            "email": "test@example.com",
            "password": "test-password",
            "region": "EU",
        },
    )
    entry.add_to_hass(hass)
    login_error = RuntimeError("Unable to contact Nissan login")

    with patch("custom_components.nissan_connect.NCISession") as mock_session:
        mock_session.return_value.login.side_effect = login_error
        with pytest.raises(ConfigEntryNotReady) as error_info:
            await async_setup_entry(hass, entry)

    assert error_info.value.__cause__ is login_error
    assert "Login failed, will retry: Unable to contact Nissan login" in caplog.text


async def test_setup_entry_vehicle_failure_does_not_log_the_full_vin(hass, caplog):
    """Request errors carry the URL, and the URL carries the VIN."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="test@example.com",
        data={
            "email": "test@example.com",
            "password": "test-password",
            "region": "EU",
        },
    )
    entry.add_to_hass(hass)
    vin = "SJNFAAZE1U1234567"
    vehicle = MagicMock(vin=vin)
    vehicle.fetch_all.side_effect = RuntimeError(
        f"Max retries exceeded with url: /car-adapter/v1/cars/{vin}/battery-status")

    with patch("custom_components.nissan_connect.NCISession") as mock_session:
        mock_session.return_value.fetch_vehicles.return_value = [vehicle]
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    assert "Could not fetch vehicles, will retry" in caplog.text
    assert "/cars/***567/battery-status" in caplog.text
    assert vin not in caplog.text


async def test_update_listener_logs_in_shared_session_once():
    session = MagicMock()
    fetch_coordinator = MagicMock()
    fetch_coordinator.async_refresh = AsyncMock()
    statistics_coordinator = MagicMock()
    poll_coordinator = MagicMock()
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock()
    hass.data = {
        DOMAIN: {
            "test@example.com": {
                DATA_VEHICLES: {
                    "vin-1": MagicMock(session=session),
                    "vin-2": MagicMock(session=session),
                },
                DATA_COORDINATOR_FETCH: fetch_coordinator,
                DATA_COORDINATOR_STATISTICS: statistics_coordinator,
                DATA_COORDINATOR_POLL: poll_coordinator,
            }
        }
    }
    entry = MagicMock(data={
        "email": "test@example.com",
        "password": "test-password",
        "interval_fetch": 10,
        "interval_statistics": 60,
    })

    await async_update_listener(hass, entry)

    hass.async_add_executor_job.assert_awaited_once_with(
        session.login,
        "test@example.com",
        "test-password",
    )
    assert fetch_coordinator.update_interval == timedelta(minutes=10)
    assert statistics_coordinator.update_interval == timedelta(minutes=60)
    fetch_coordinator.async_refresh.assert_awaited_once_with()
    poll_coordinator.update_config.assert_called_once_with(entry.data)


async def test_migrate_entry_leaves_current_version_alone(hass):
    data = {
        "email": "test@example.com",
        "password": "test-password",
        "region": "EU",
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_VERSION,
        data=data,
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is True

    assert entry.version == CONFIG_VERSION
    assert entry.data == data


async def test_migrate_entry_refuses_backwards_migration(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONFIG_VERSION + 1,
        data={"email": "test@example.com", "region": "EU"},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is False


async def test_setup_rewrites_legacy_device_identifiers(hass):
    """(domain, tenant, vin) becomes (domain, vin), in place.

    Updating rather than recreating the device is what keeps its entities,
    their entity IDs and the user's rename.
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="a@b.c",
        data={"email": "a@b.c", "password": "p", "region": "EU"},
    )
    entry.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "nissan", "TEST-VIN")},
        name="Car",
    )
    device_registry.async_update_device(device.id, name_by_user="My Leaf")
    entity = entity_registry.async_get_or_create(
        "sensor", DOMAIN, "a@b.c_TEST-VIN_battery_level",
        config_entry=entry, device_id=device.id,
        suggested_object_id="my_leaf_battery_level",
    )

    coordinator = MagicMock()
    coordinator.async_refresh = AsyncMock()
    with (
        patch("custom_components.nissan_connect.NCISession") as mock_session,
        patch(
            "homeassistant.config_entries.ConfigEntries.async_forward_entry_setups"
        ),
        patch("custom_components.nissan_connect.KamereonFetchCoordinator",
              return_value=coordinator),
        patch("custom_components.nissan_connect.KamereonPollCoordinator",
              return_value=coordinator),
        patch("custom_components.nissan_connect.StatisticsCoordinator",
              return_value=coordinator),
    ):
        mock_session.return_value.fetch_vehicles.return_value = [
            MagicMock(vin="TEST-VIN")
        ]
        assert await async_setup_entry(hass, entry) is True

    migrated_device = device_registry.async_get(device.id)
    assert migrated_device.id == device.id, "updated, not replaced"
    assert migrated_device.identifiers == {(DOMAIN, "TEST-VIN")}
    assert migrated_device.name_by_user == "My Leaf"

    migrated_entity = entity_registry.async_get(entity.entity_id)
    assert migrated_entity is not None
    assert migrated_entity.device_id == device.id
    assert migrated_entity.entity_id == "sensor.my_leaf_battery_level"


async def test_get_trips(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "account", "save_trips": True},
                            state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "VIN")})
    car = MagicMock(vin="VIN", features=[Feature.DRIVING_JOURNEY_HISTORY])
    car.fetch_trip_histories.return_value = []
    account = {DATA_VEHICLES: {"VIN": car}}
    hass.data[DOMAIN] = {"account": account}
    await async_setup(hass, {})
    action = (await async_get_all_descriptions(hass))[DOMAIN]["get_trips"]
    assert set(action["fields"]) == {"device_id", "start", "end"}

    async def read(**changes):
        return await hass.services.async_call(DOMAIN, "get_trips", {
            "device_id": device.id, "start": "2026-03-01", "end": "2026-03-02", **changes
        }, blocking=True, return_response=True)

    def setup():
        coordinator = StatisticsCoordinator(hass, entry.data, entry)
        account[DATA_COORDINATOR_STATISTICS] = coordinator
        return coordinator

    trips = [(f"2026-03-01T0{n}:00:00+00:00", n) for n in (3, 5, 1, 4, 2, 6)]
    await StatisticsCoordinator(hass, {"email": "account"}, entry).async_refresh()
    car.fetch_journeys.assert_not_called()
    car.fetch_journeys.return_value = trips
    coordinator = setup()
    with patch("homeassistant.helpers.storage.Store.async_save"):
        await coordinator.async_refresh()
    with pytest.raises(ServiceValidationError):
        await read()
    await coordinator.async_refresh()
    with patch("homeassistant.helpers.storage.Store.async_save") as save:
        await coordinator.async_refresh()
        save.assert_not_called()
    assert [t["distance_km"] for t in (await read())["trips"]] == [1, 2, 3, 4, 5, 6]
    sensor = StatisticSensor(coordinator, car, "daily", None, "daily_trips", "mdi:hiking", None, None, 0)
    assert [t["distance_km"] for t in sensor.extra_state_attributes["recent_trips"]] == [6, 5, 4, 3, 2]
    assert await read(start="2026-03-02") == {"trips": []}
    for invalid in ({"device_id": "unknown"}, {"end": "2026-02-28"}):
        with pytest.raises(ServiceValidationError):
            await read(**invalid)

    old, coordinator = coordinator, setup()
    car.fetch_journeys.return_value = [("2026-03-01T10:00:00+00:00", 7)]
    await old.async_refresh()
    assert len((await read())["trips"]) == 6

    car.fetch_journeys.side_effect = ValueError()
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert len((await read())["trips"]) == 6
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    with pytest.raises(ServiceValidationError):
        await read()
    entry.mock_state(hass, ConfigEntryState.LOADED)
    await async_remove_entry(hass, entry)
    await setup().async_refresh()
    with pytest.raises(ServiceValidationError):
        await read()
