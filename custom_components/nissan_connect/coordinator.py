import logging

from calendar import monthrange
from collections import Counter
from datetime import timedelta
from time import time
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from .const import DOMAIN, DATA_VEHICLES, DEFAULT_INTERVAL_POLL, DEFAULT_INTERVAL_CHARGING, DEFAULT_INTERVAL_STATISTICS, DEFAULT_INTERVAL_FETCH, DATA_COORDINATOR_FETCH, DATA_COORDINATOR_POLL, DATA_COORDINATOR_STATISTICS
from .kamereon import Feature, PluggedStatus, ChargingStatus, Period, NissanAuthError, redact_vin

_LOGGER = logging.getLogger(__name__)


class VehicleCoordinator(DataUpdateCoordinator):
    """Coordinator that updates each vehicle on its own.

    One car failing must not stop the others from updating, nor make their
    entities unavailable. Failures are tracked per VIN in failed_vins, and
    the update as a whole only fails when every vehicle did.
    """

    def __init__(self, hass, config, **kwargs):
        super().__init__(hass, _LOGGER, **kwargs)
        self._hass = hass
        self._account_id = config['email']
        self._vehicles = hass.data[DOMAIN][self._account_id][DATA_VEHICLES]
        self.failed_vins = set()

    async def _async_update_vehicles(self, update):
        """Run update(vin) for every vehicle, recording which ones failed."""
        failed = set()
        for vin in self._vehicles:
            try:
                await update(vin)
            except NissanAuthError as error:
                raise ConfigEntryAuthFailed("Nissan authentication failed") from error
            except Exception as error:
                _LOGGER.warning("Error communicating with API for #%s: %s",
                                vin[-3:], redact_vin(error, vin))
                failed.add(vin)

        self.failed_vins = failed
        if self._vehicles and failed == set(self._vehicles):
            raise UpdateFailed("Error communicating with API")


class KamereonFetchCoordinator(VehicleCoordinator):
    def __init__(self, hass, config):
        """Coordinator to fetch the latest states."""
        super().__init__(
            hass,
            config,
            name="Update Coordinator",
            update_interval=timedelta(minutes=config.get("interval_fetch", DEFAULT_INTERVAL_FETCH)),
        )

    async def _async_update_data(self):
        """Fetch data from API."""
        async def fetch(vin):
            await self._hass.async_add_executor_job(self._vehicles[vin].fetch_all)

        await self._async_update_vehicles(fetch)

        # Set interval for polling (the other coordinator)
        self._hass.data[DOMAIN][self._account_id][DATA_COORDINATOR_POLL].set_next_interval()

        return True


class KamereonPollCoordinator(VehicleCoordinator):
    def __init__(self, hass, config):
        """Coordinator to poll the car for updates."""
        super().__init__(
            hass,
            config,
            name="Poll Coordinator",
            # This interval is overwritten by _set_next_interval in the first run
            update_interval=timedelta(minutes=15),
        )
        self._config = config
        
        self._pluggednotcharging = {key: 0 for key in self._vehicles}
        self._intervals = {key: 0 for key in self._vehicles}
        self._last_updated = {key: 0 for key in self._vehicles}
        self._force_update = {key: False for key in self._vehicles}

    def update_config(self, config):
        """Use new options, such as the intervals changed in the options flow."""
        self._config = dict(config)

    def set_next_interval(self):
        """Calculate the next update interval."""
        # A negative interval would schedule the next refresh in the past, so the
        # coordinator would refresh in a tight loop. Clamp to 0 (polling disabled).
        interval = max(0, self._config.get("interval", DEFAULT_INTERVAL_POLL))
        interval_charging = max(0, self._config.get("interval_charging", DEFAULT_INTERVAL_CHARGING))
        
        # Get the shortest interval from all vehicles
        for vehicle in self._vehicles:
            # Initially set interval to default
            new_interval = interval

            # EV, decide which time to use based on whether we are plugged in or not
            if Feature.BATTERY_STATUS in self._vehicles[vehicle].features and self._vehicles[vehicle].plugged_in == PluggedStatus.PLUGGED:
                # If we are plugged in but not charging, increment a counter
                if self._vehicles[vehicle].charging != ChargingStatus.CHARGING:
                    self._pluggednotcharging[vehicle] += 1
                else: # If we are plugged in and charging, reset counter
                    self._pluggednotcharging[vehicle] = 0

                # If we haven't hit the counter limit, use the shorter interval
                if self._pluggednotcharging[vehicle] < 5:
                    new_interval = interval_charging

            # Update every minute if HVAC on
            if self._vehicles[vehicle].hvac_status:
                new_interval = 1

            # If the interval has changed, force next update
            if new_interval != self._intervals[vehicle]:
                _LOGGER.debug(f"Changing #{vehicle[-3:]} update interval to {new_interval} minutes")
                self._force_update[vehicle] = True
            
            self._intervals[vehicle] = new_interval
        
        # Set the coordinator to update at the shortest interval
        shortest_interval = min(self._intervals.values())

        # timedelta.seconds drops whole days, so intervals of 24h or more never
        # compared equal here and the timer was re-armed on every call.
        current_interval = (
            self.update_interval.total_seconds() / 60
            if self.update_interval is not None
            else None
        )

        if shortest_interval != current_interval:
            _LOGGER.debug(f"Changing coordinator update interval to {shortest_interval} minutes")
            self.update_interval = timedelta(minutes=shortest_interval)
            self._async_unsub_refresh()
            if self._listeners:
                self._schedule_refresh()

    async def _async_update_data(self):
        """Fetch data from API."""
        async def poll(vehicle):
            time_since_updated = round((time() - self._last_updated[vehicle]) / 60)
            if not self._intervals[vehicle] == 0 and (self._force_update[vehicle] or time_since_updated >= self._intervals[vehicle]):
                _LOGGER.debug("Polling #%s as %d mins have elapsed (interval %d)", vehicle[-3:], time_since_updated, self._intervals[vehicle])
                self._last_updated[vehicle] = int(time())
                self._force_update[vehicle] = False
                await self._hass.async_add_executor_job(self._vehicles[vehicle].refresh)
            else:
                _LOGGER.debug("NOT polling #%s. %d mins have elapsed (interval %d)", vehicle[-3:], time_since_updated, self._intervals[vehicle])

        await self._async_update_vehicles(poll)

        self._hass.async_create_task(self._hass.data[DOMAIN][self._account_id][DATA_COORDINATOR_FETCH].async_refresh())
        return True


def trip_store(hass, entry):
    return Store(hass, 1, f"{DOMAIN}.trips.{entry.entry_id}",
                 atomic_writes=True, serialize_in_event_loop=False)


def trip_rows(pairs):
    return [{"end": stamp, "distance_km": km} for stamp, km in pairs]


class StatisticsCoordinator(VehicleCoordinator):
    def __init__(self, hass, config, entry=None):
        """Initialise coordinator."""
        super().__init__(
            hass,
            config,
            name="Statistics Coordinator",
            config_entry=entry,
            update_interval=timedelta(minutes=config.get("interval_statistics", DEFAULT_INTERVAL_STATISTICS)),
        )

        self.trip_store = trip_store(hass, entry) if config.get("save_trips") else None
        self.trips = None

    async def _async_update_trips(self, vin, data):
        entry = self.config_entry
        device_id = dr.async_get_device_id_by_identifier(self.hass, (DOMAIN, vin), config_entry_id=entry.entry_id)
        if self.trips is None:
            self.trips = await self.trip_store.async_load() or {}
        today = dt_util.utcnow().date()
        try:
            batch = await self._hass.async_add_executor_job(
                self._vehicles[vin].fetch_journeys, today - timedelta(days=9), today)
        except Exception as error:
            _LOGGER.debug("Trip list unavailable: %s", type(error).__name__)
        else:
            # A reload can replace the coordinator while the GET is in flight.
            if (self._hass.data[DOMAIN].get(self._account_id, {}).get(DATA_COORDINATOR_STATISTICS) is not self
                    or not entry.data.get("save_trips")
                    or entry.state not in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS)):
                return
            # There is no trip ID. Keep the highest multiplicity in any one response.
            previous = self.trips.get(device_id, [])
            added = Counter(batch) - Counter(map(tuple, previous))
            if added or device_id not in self.trips:
                rows = sorted(previous + [list(pair) for pair in added.elements()])
                await self.trip_store.async_save({**self.trips, device_id: rows})
                self.trips = await self.trip_store.async_load() or {}
        if device_id in self.trips:
            data["recent_trips"] = trip_rows(reversed(self.trips[device_id][-5:]))

    async def _async_update_data(self):
        """Fetch data from API."""
        output = {}

        async def fetch(vehicle):
            if not Feature.DRIVING_JOURNEY_HISTORY in self._vehicles[vehicle].features:
                return

            output[vehicle] = {
                'daily': await self._hass.async_add_executor_job(self._vehicles[vehicle].fetch_trip_histories, Period.DAILY),
                'monthly': await self._hass.async_add_executor_job(self._vehicles[vehicle].fetch_trip_histories, Period.MONTHLY)
            }
            if self.trip_store:
                try:
                    await self._async_update_trips(vehicle, output[vehicle])
                except Exception as error:
                    _LOGGER.warning("Trip history unavailable: %s", type(error).__name__)

        await self._async_update_vehicles(fetch)

        # Match the UTC periods after fetching, even if a request crossed midnight.
        today = dt_util.utcnow().date()
        last_day = monthrange(today.year, today.month)[1]
        for data in output.values():
            self._select_period(data, 'daily', today, today)
            self._select_period(data, 'monthly', today.replace(day=1), today.replace(day=last_day))

        return output

    @staticmethod
    def _select_period(data, key, start, end):
        """Keep an empty list for no trips, but omit a period with only mismatched data."""
        if not data[key]:
            return
        for summary in data[key]:
            if getattr(summary, 'start', None) == start and getattr(summary, 'end', None) == end:
                data[key] = [summary]
                return
        del data[key]
