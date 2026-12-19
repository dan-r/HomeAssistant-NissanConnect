"""Support for Kamereon cars."""
from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.const import STATE_UNKNOWN

from .base import KamereonEntity
from .kamereon import ChargingStatus, PluggedStatus, LockStatus, Feature
from .const import DOMAIN, DATA_VEHICLES, DATA_COORDINATOR_FETCH

async def async_setup_entry(hass, config, async_add_entities):
    """Set up the Kamereon sensors."""
    account_id = config.data['email']

    data = hass.data[DOMAIN][account_id][DATA_VEHICLES]
    coordinator = hass.data[DOMAIN][account_id][DATA_COORDINATOR_FETCH]

    entities = []

    for vehicle in data:
        if Feature.BATTERY_STATUS in data[vehicle].features:
            entities += [ChargingStatusEntity(coordinator, data[vehicle]),
                         PluggedStatusEntity(coordinator, data[vehicle])]
        if Feature.LOCK_STATUS_CHECK in data[vehicle].features:
            entities += [LockStatusEntity(coordinator, data[vehicle])]

    for vehicle in data:
        if data[vehicle].warning_lamps is not None:
            entities.append(WarningLampsEntity(coordinator, data[vehicle]))
        if data[vehicle].engine_hood is not None:
            entities.append(EngineHoodEntity(coordinator, data[vehicle]))

    async_add_entities(entities, update_before_add=True)


class ChargingStatusEntity(KamereonEntity, BinarySensorEntity):
    """Representation of charging status."""
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_translation_key = "charging"

    @property
    def icon(self):
        """Return the icon."""
        return 'mdi:{}'.format('battery-charging' if self.is_on else 'battery-off')

    @property
    def is_on(self):
        """Return True if the binary sensor is on."""
        if self.vehicle.charging is None:
            return STATE_UNKNOWN
        return self.vehicle.charging is ChargingStatus.CHARGING

    @property
    def device_state_attributes(self):
        a = KamereonEntity.device_state_attributes.fget(self)
        a.update({
            'charging_speed': self.vehicle.charging_speed.value,
            'last_updated': self.vehicle.battery_status_last_updated,
        })
        return a


# The oil pressure switch reads 1 on a car with no lamp lit and the oil pressure
# warning off, so it looks like a switch state and is not counted as a warning
NOT_WARNINGS = ('oilPressureSwitch',)


class WarningLampsEntity(KamereonEntity, BinarySensorEntity):
    """On when a warning lamp of the instrument cluster is on."""
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "warning_lamps"
    _attr_icon = "mdi:car-light-alert"

    def _active(self):
        return sorted(k for k, v in (self.vehicle.warning_lamps or {}).items() if v and k not in NOT_WARNINGS)

    @property
    def is_on(self):
        if self.vehicle.warning_lamps is None:
            return None
        return bool(self._active())

    @property
    def extra_state_attributes(self):
        return {'active': self._active(), 'lamps': self.vehicle.warning_lamps}


class EngineHoodEntity(KamereonEntity, BinarySensorEntity):
    """On when the engine hood is open."""
    _attr_device_class = BinarySensorDeviceClass.DOOR
    _attr_translation_key = "engine_hood"

    @property
    def is_on(self):
        hood = self.vehicle.engine_hood
        return None if hood not in ('open', 'closed') else hood == 'open'


class PluggedStatusEntity(KamereonEntity, BinarySensorEntity):
    """Representation of plugged status."""
    _attr_device_class = BinarySensorDeviceClass.PLUG
    _attr_translation_key = "plugged"

    @property
    def icon(self):
        """Return the icon."""
        return 'mdi:{}'.format('power-plug' if self.is_on else 'power-plug-off')

    @property
    def is_on(self):
        """Return True if the binary sensor is on."""
        if self.vehicle.plugged_in is None:
            return STATE_UNKNOWN
        return self.vehicle.plugged_in is PluggedStatus.PLUGGED

    @property
    def device_state_attributes(self):
        a = KamereonEntity.device_state_attributes.fget(self)
        a.update({
            'plugged_in_time': self.vehicle.plugged_in_time,
            'unplugged_time': self.vehicle.unplugged_time,
            'last_updated': self.vehicle.battery_status_last_updated,
        })
        return a


class LockStatusEntity(KamereonEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.LOCK
    _attr_translation_key = "doors_locked"

    @property
    def icon(self):
        """Return the icon."""
        if self.vehicle.lock_status is None:
            return 'mdi:car-door'
        return 'mdi:car-door-lock' if self.vehicle.lock_status == LockStatus.LOCKED else 'mdi:car-door-lock-open'

    @property
    def is_on(self):
        # Without data the state is unknown. Reporting "off" would claim the
        # car is locked.
        if self.vehicle.lock_status is None:
            return None
        return self.vehicle.lock_status == LockStatus.UNLOCKED
