from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.nissan_connect.sensor import TemperatureUpdatedSensor

# The hvac-status timestamp of a Qashqai J12, stuck for days
STUCK = datetime(2026, 12, 17, 17, 25, 10, tzinfo=timezone.utc)
TRIP = datetime(2026, 12, 22, 17, 16, 48, tzinfo=timezone.utc)


def _vehicle(temperature=22.0, hvac=STUCK, reported=TRIP):
    return MagicMock(internal_temperature=temperature,
                     hvac_status_last_updated=hvac, last_updated=reported)


async def _add(vehicle, stored=None):
    sensor = TemperatureUpdatedSensor(MagicMock(), vehicle)
    sensor.async_write_ha_state = MagicMock()
    extra = MagicMock(as_dict=lambda: stored) if stored is not None else None
    sensor.async_get_last_extra_data = AsyncMock(return_value=extra)
    await sensor.async_added_to_hass()
    return sensor


@pytest.mark.asyncio
async def test_first_start_uses_the_latest_report_of_the_car():
    assert (await _add(_vehicle())).state == TRIP.isoformat()


@pytest.mark.asyncio
async def test_new_temperature_moves_the_time_despite_a_stuck_timestamp():
    vehicle = _vehicle()
    sensor = await _add(vehicle)
    vehicle.internal_temperature = 7.0
    vehicle.last_updated = TRIP + timedelta(hours=14)
    sensor._handle_coordinator_update()
    assert sensor.state == (TRIP + timedelta(hours=14)).isoformat()
    sensor.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_same_temperature_keeps_the_time():
    vehicle = _vehicle()
    sensor = await _add(vehicle)
    vehicle.last_updated = TRIP + timedelta(hours=1)
    sensor._handle_coordinator_update()
    assert sensor.state == TRIP.isoformat()


@pytest.mark.asyncio
async def test_change_without_a_newer_report_uses_the_fetch_time():
    vehicle = _vehicle()
    sensor = await _add(vehicle)
    before = datetime.now(timezone.utc)
    sensor._changed = before
    vehicle.internal_temperature = 10.0
    sensor._handle_coordinator_update()
    assert datetime.fromisoformat(sensor.state) >= before


@pytest.mark.asyncio
async def test_restart_keeps_the_stored_time():
    first = await _add(_vehicle())
    stored = first.extra_restore_state_data.as_dict()
    again = await _add(_vehicle(reported=TRIP + timedelta(hours=3)), stored)
    assert again.state == TRIP.isoformat()


@pytest.mark.asyncio
async def test_change_while_home_assistant_was_off():
    stored = {'temperature': 22.0, 'changed': TRIP.isoformat()}
    later = TRIP + timedelta(hours=14)
    assert (await _add(_vehicle(9.0, reported=later), stored)).state == later.isoformat()


@pytest.mark.asyncio
async def test_missing_temperature_is_not_a_change():
    vehicle = _vehicle()
    sensor = await _add(vehicle)
    vehicle.internal_temperature = None
    vehicle.last_updated = TRIP + timedelta(hours=1)
    sensor._handle_coordinator_update()
    vehicle.internal_temperature = 22.0
    sensor._handle_coordinator_update()
    assert sensor.state == TRIP.isoformat()


@pytest.mark.asyncio
async def test_newer_timestamp_of_the_car_wins():
    newer = TRIP + timedelta(hours=2)
    assert (await _add(_vehicle(hvac=newer))).state == newer.isoformat()


@pytest.mark.asyncio
async def test_no_data():
    assert (await _add(_vehicle(None, None, None))).state is None
