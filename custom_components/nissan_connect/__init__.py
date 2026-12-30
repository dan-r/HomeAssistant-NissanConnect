import logging
from datetime import timedelta
import voluptuous as vol
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_get_config_entry, async_register_admin_service
from homeassistant.helpers import device_registry as dr
from .kamereon import NCISession, NissanAuthError, redact_vin
from .coordinator import KamereonFetchCoordinator, KamereonPollCoordinator, StatisticsCoordinator, trip_rows, trip_store
from .const import *

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass, config) -> bool:
    async def get_trips(call):
        start, end = call.data["start"], call.data["end"]
        if not 0 <= (end - start).days <= 366:
            raise ServiceValidationError("Select 1 to 367 days in chronological order")
        device = dr.async_get(hass).async_get(call.data["device_id"])
        if not device or not device.config_entry_id:
            raise ServiceValidationError("Unknown vehicle")
        entry = async_get_config_entry(hass, DOMAIN, device.config_entry_id)
        saved = await trip_store(hass, entry).async_load() if entry.data.get("save_trips") else None
        if not saved or device.id not in saved:
            raise ServiceValidationError("No saved trip history for this vehicle")
        first, last = start.isoformat(), end.isoformat()
        return {"trips": trip_rows(row for row in saved[device.id] if first <= row[0][:10] <= last)}

    async_register_admin_service(
        hass, DOMAIN, "get_trips", get_trips,
        schema=vol.Schema({"device_id": str, "start": cv.date, "end": cv.date}, required=True),
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_remove_entry(hass, entry):
    """Forget local history when the account is removed."""
    await trip_store(hass, entry).async_remove()


async def async_update_listener(hass, entry):
    """Handle options flow credentials update."""
    config = entry.data
    account_id = config['email']

    stats = hass.data[DOMAIN][account_id][DATA_COORDINATOR_STATISTICS]
    if "save_trips" in config and bool(stats.trip_store) != config["save_trips"]:
        await hass.config_entries.async_reload(entry.entry_id)
        return

    sessions = {
        vehicle.session
        for vehicle in hass.data[DOMAIN][account_id][DATA_VEHICLES].values()
    }
    for session in sessions:
        await hass.async_add_executor_job(
            session.login,
            config.get("email"),
            config.get("password"),
        )

    # Update intervals for coordinators
    hass.data[DOMAIN][account_id][DATA_COORDINATOR_STATISTICS].update_interval = timedelta(minutes=config.get("interval_statistics", DEFAULT_INTERVAL_STATISTICS))
    hass.data[DOMAIN][account_id][DATA_COORDINATOR_FETCH].update_interval = timedelta(minutes=config.get("interval_fetch", DEFAULT_INTERVAL_FETCH))
    # The poll intervals are applied by set_next_interval(), which the fetch
    # coordinator calls after the refresh below
    hass.data[DOMAIN][account_id][DATA_COORDINATOR_POLL].update_config(config)

    # Refresh fetch coordinator
    await hass.data[DOMAIN][account_id][DATA_COORDINATOR_FETCH].async_refresh()


async def async_setup_entry(hass, entry):
    """This is called from the config flow."""
    account_id = entry.data['email']

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN].setdefault(account_id, {})

    config = dict(entry.data)

    # Devices were once registered with a (domain, tenant, vin) identifier.
    # This rewrites them to (domain, vin) in place without affecting the device.
    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        legacy = {i for i in device.identifiers if i[0] == DOMAIN and len(i) == 3}
        if legacy:
            device_registry.async_update_device(
                device.id,
                new_identifiers={(DOMAIN, i[2]) for i in legacy}
                | (device.identifiers - legacy),
            )

    kamereon_session = NCISession(
        region=config["region"],
        unique_id=entry.unique_id
    )

    data = hass.data[DOMAIN][account_id] = {
        DATA_VEHICLES: {}
    }

    _LOGGER.info("Logging in to service")
    try:
        await hass.async_add_executor_job(kamereon_session.login,
                                          config.get("email"),
                                          config.get("password")
                                          )
    except NissanAuthError as error:
        raise ConfigEntryAuthFailed("Nissan authentication failed") from error
    except Exception as error:
        _LOGGER.warning("Login failed, will retry: %s", error)
        raise ConfigEntryNotReady("Could not reach the Nissan API") from error

    _LOGGER.debug("Finding vehicles")
    vehicles = []
    try:
        vehicles = await hass.async_add_executor_job(kamereon_session.fetch_vehicles)
        for vehicle in vehicles:
            await hass.async_add_executor_job(vehicle.fetch_all)
            if vehicle.vin not in data[DATA_VEHICLES]:
                data[DATA_VEHICLES][vehicle.vin] = vehicle
    except NissanAuthError as error:
        raise ConfigEntryAuthFailed("Nissan authentication failed") from error
    except Exception as error:
        message = str(error)
        for vehicle in vehicles:
            message = redact_vin(message, vehicle.vin)
        _LOGGER.warning("Could not fetch vehicles, will retry: %s", message)
        raise ConfigEntryNotReady("Could not reach the Nissan API") from error

    coordinator = data[DATA_COORDINATOR_FETCH] = KamereonFetchCoordinator(hass, config)
    poll_coordinator = data[DATA_COORDINATOR_POLL] = KamereonPollCoordinator(hass, config)
    stats_coordinator = data[DATA_COORDINATOR_STATISTICS] = StatisticsCoordinator(
        hass, config, entry)

    _LOGGER.debug("Initialising entities")
    await hass.config_entries.async_forward_entry_setups(entry, ENTITY_TYPES)

    # Init fetch and state coordinators. Not async_config_entry_first_refresh:
    # the platforms are already set up, so a failure must not raise
    # ConfigEntryNotReady here. The vehicles were fetched above, and a failed
    # refresh only marks the affected entities unavailable until the next one.
    await coordinator.async_refresh()
    await stats_coordinator.async_refresh()

    # Init poll coordinator and ensure it runs
    entry.async_on_unload(
            poll_coordinator.async_add_listener(
                lambda *args: None, None
            )
    )
    await poll_coordinator.async_refresh()

    entry.async_on_unload(entry.add_update_listener(async_update_listener))

    return True


async def async_unload_entry(hass, entry):
    """Unload a config entry."""

    return await hass.config_entries.async_unload_platforms(entry, ENTITY_TYPES)


async def async_migrate_entry(hass, config_entry) -> bool:
    """Migrate old entry."""
    # Version number has gone backwards
    if CONFIG_VERSION < config_entry.version:
        _LOGGER.error(
            "Backwards migration not possible. Please update the integration.")
        return False

    # Version number has gone up
    if config_entry.version < CONFIG_VERSION:
        _LOGGER.debug("Migrating from version %s", config_entry.version)
        new_data = dict(config_entry.data)

        hass.config_entries.async_update_entry(
            config_entry,
            data=new_data,
            version=CONFIG_VERSION,
        )

        _LOGGER.debug("Migration to version %s successful",
                      config_entry.version)

    return True
