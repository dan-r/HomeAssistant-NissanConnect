"""Trip sensors should only use summaries for the current UTC period."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.nissan_connect.const import DATA_VEHICLES, DOMAIN
from custom_components.nissan_connect.coordinator import StatisticsCoordinator
from custom_components.nissan_connect.kamereon import Feature, Period
from custom_components.nissan_connect.sensor import StatisticSensor


@pytest.mark.parametrize("period", [Period.DAILY, Period.MONTHLY])
async def test_trip_period_rollover(hass, freezer, period):
    freezer.move_to("2025-12-31 23:59:59+00:00")
    daily = period == Period.DAILY
    december = SimpleNamespace(
        start=date(2025, 12, 31 if daily else 1), end=date(2025, 12, 31), trip_count=8,
    )
    january = SimpleNamespace(
        start=date(2026, 1, 1), end=date(2026, 1, 1 if daily else 31), trip_count=3,
    )
    summaries = [december]
    vehicle = Mock(vin="VIN", features=[Feature.DRIVING_JOURNEY_HISTORY])
    vehicle.fetch_trip_histories.side_effect = lambda p: summaries if p == period else []
    hass.data[DOMAIN] = {"account": {DATA_VEHICLES: {vehicle.vin: vehicle}}}
    coordinator = StatisticsCoordinator(hass, {"email": "account"})
    key = "daily" if daily else "monthly"
    sensor = StatisticSensor(
        coordinator, vehicle, key, lambda s: s.trip_count,
        f"{key}_trips", "mdi:hiking", None, None, 0,
    )
    sensor.async_write_ha_state = Mock()

    async def refresh():
        await coordinator.async_refresh()
        sensor._handle_coordinator_update()
        return sensor.native_value

    assert await refresh() == 8
    freezer.move_to("2026-01-01 00:00:00+00:00")
    assert await refresh() is None

    # Both periods start on January 1, but their end dates differ.
    summaries.append(SimpleNamespace(
        start=date(2026, 1, 1), end=date(2026, 1, 31 if daily else 1), trip_count=5,
    ))
    summaries.append(january)
    assert await refresh() == 3

    summaries.clear()
    assert await refresh() == 0


@pytest.mark.parametrize("counts", [(2, 4), (4, 2)])
async def test_the_summary_with_most_trips_is_used(hass, freezer, counts):
    """Some cars return a summary per user for the same day, and one can miss trips."""
    freezer.move_to("2026-01-02 12:00:00+00:00")
    day = date(2026, 1, 2)
    summaries = [SimpleNamespace(start=day, end=day, trip_count=count) for count in counts]
    vehicle = Mock(vin="VIN", features=[Feature.DRIVING_JOURNEY_HISTORY])
    vehicle.fetch_trip_histories.side_effect = lambda p: list(summaries) if p == Period.DAILY else []
    hass.data[DOMAIN] = {"account": {DATA_VEHICLES: {vehicle.vin: vehicle}}}
    coordinator = StatisticsCoordinator(hass, {"email": "account"})

    await coordinator.async_refresh()

    assert [s.trip_count for s in coordinator.data["VIN"]["daily"]] == [4]
