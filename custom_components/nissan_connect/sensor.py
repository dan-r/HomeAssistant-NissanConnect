import logging
import math

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.components.sensor import SensorStateClass
from .base import KamereonEntity
from .kamereon import ChargingSpeed, Feature
from .const import DOMAIN, DATA_VEHICLES, DATA_COORDINATOR_FETCH, DATA_COORDINATOR_STATISTICS
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config, async_add_entities):
    """Set up the Kamereon sensors."""
    account_id = config.data['email']

    data = hass.data[DOMAIN][account_id][DATA_VEHICLES]
    coordinator = hass.data[DOMAIN][account_id][DATA_COORDINATOR_FETCH]
    coordinator_stats = hass.data[DOMAIN][account_id][DATA_COORDINATOR_STATISTICS]

    entities = []

    imperial_distance = config.data.get("imperial_distance", False)

    for vehicle in data:
        entities.append(TimestampSensor(coordinator, data[vehicle], 'last_updated', 'last_updated', 'mdi:clock-time-eleven-outline'))

        if Feature.BATTERY_STATUS in data[vehicle].features or data[vehicle].range_hvac_on is not None:
            entities.append(RangeSensor(coordinator, data[vehicle], True, imperial_distance))
        if Feature.BATTERY_STATUS in data[vehicle].features:
            entities.append(BatteryLevelSensor(coordinator, data[vehicle]))
        if data[vehicle].charge_time_required_to_full[ChargingSpeed.NORMAL] is not None:
            entities += [ChargeTimeRequiredSensor(coordinator, data[vehicle], ChargingSpeed.NORMAL),
                         ChargeTimeRequiredSensor(coordinator, data[vehicle], ChargingSpeed.FAST)]
        if data[vehicle].charge_time_required_to_full[ChargingSpeed.ADAPTIVE] is not None:
            entities.append(ChargeTimeRequiredSensor(coordinator, data[vehicle], ChargingSpeed.ADAPTIVE))
        if data[vehicle].range_hvac_off is not None:
            entities.append(RangeSensor(coordinator, data[vehicle], False, imperial_distance))
        if data[vehicle].fuel_autonomy is not None:
            entities.append(FuelRangeSensor(coordinator, data[vehicle], imperial_distance))
        if data[vehicle].fuel_quantity is not None and Feature.BATTERY_STATUS not in data[vehicle].features:
            entities.append(FuelQuantitySensor(coordinator, data[vehicle]))
        if data[vehicle].fuel_level is not None:
            entities.append(FuelLevelSensor(coordinator, data[vehicle]))
        if data[vehicle].internal_temperature is not None:
            entities.append(InternalTemperatureSensor(coordinator, data[vehicle]))
        if data[vehicle].external_temperature is not None:
            entities.append(ExternalTemperatureSensor(coordinator, data[vehicle]))
        for key, attribute, api_key, icon, device_class, unit in (
            ('api_battery_level', 'battery_level', 'batteryLevel', 'mdi:battery', SensorDeviceClass.BATTERY, PERCENTAGE),
            ('api_gps_direction', 'gps_direction', 'gpsDirection', 'mdi:compass-outline', None, None),
            ('service_due_mileage', 'due_mileage', 'dueMileage', 'mdi:car-wrench', SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS),
            ('ivc_software_version', '_ivc_software_version', 'ivc.swVersion', 'mdi:chip', None, None),
            ('ivi_supplier_software_version', '_ivi_supplier_software_version', 'ivi.supplierSwVersion', 'mdi:chip', None, None),
            ('vehicle_information', 'model_name', 'vehicleInformation', 'mdi:car-info', None, None),
        ):
            if attribute == 'battery_level' and Feature.BATTERY_STATUS in data[vehicle].features:
                continue
            sensor = VehicleTelemetrySensor(coordinator, data[vehicle], key, attribute, api_key,
                                            icon, device_class, unit, imperial_distance)
            if sensor.native_value is not None:
                entities.append(sensor)
        if Feature.DRIVING_JOURNEY_HISTORY in data[vehicle].features:
            entities += [
                StatisticSensor(coordinator_stats, data[vehicle], 'daily', lambda x: x.total_distance, 'daily_distance', 'mdi:map-marker-distance', SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS, 0, imperial_distance),
                StatisticSensor(coordinator_stats, data[vehicle], 'daily', lambda x: x.trip_count, 'daily_trips', 'mdi:hiking', None, None, 0),
                StatisticSensor(coordinator_stats, data[vehicle], 'monthly', lambda x: x.total_distance, 'monthly_distance', 'mdi:map-marker-distance', SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS, 0, imperial_distance),
                StatisticSensor(coordinator_stats, data[vehicle], 'monthly', lambda x: x.trip_count, 'monthly_trips', 'mdi:hiking',  None, None, 0),
            ]
            if Feature.BATTERY_STATUS in data[vehicle].features:
                entities += [
                    StatisticSensor(coordinator_stats, data[vehicle], 'daily', lambda x: x.total_distance / x.consumed_electricity, 'daily_efficiency', 'mdi:ev-station', SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS, 2, imperial_distance, state_class=SensorStateClass.MEASUREMENT),
                    StatisticSensor(coordinator_stats, data[vehicle], 'monthly', lambda x: x.total_distance / x.consumed_electricity, 'monthly_efficiency', 'mdi:ev-station', SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS, 2, imperial_distance, state_class=SensorStateClass.MEASUREMENT),
                ]
            for period in ('daily', 'monthly'):
                entities.append(TripTelemetrySensor(coordinator_stats, data[vehicle], period,
                    lambda summary: _trip_total(summary, 'total_duration'), f'{period}_driving_duration', 'mdi:timer-outline',
                    SensorDeviceClass.DURATION, UnitOfTime.MINUTES, 0, api_key='duration'))
                if Feature.BATTERY_STATUS not in data[vehicle].features:
                    entities.append(TripTelemetrySensor(coordinator_stats, data[vehicle], period,
                        lambda summary: _trip_total(summary, 'consumed_fuel'), f'{period}_consumed_fuel', 'mdi:gas-station',
                        SensorDeviceClass.VOLUME, UnitOfVolume.LITERS, 2, api_key='consumedFuel'))

        entities.append(OdometerSensor(coordinator, data[vehicle], imperial_distance))

    async_add_entities(entities, update_before_add=True)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _trip_total(summary, attribute):
    value = getattr(summary, attribute, None)
    return value if _is_number(value) and value >= 0 else None


class TelemetryMixin:
    """Keep new entity IDs independent of translations and vehicle nicknames."""

    @property
    def suggested_object_id(self):
        return self._attr_translation_key

    @property
    def unique_id(self):
        if self.vehicle.session.unique_id:
            return super().unique_id
        return f'{self.vehicle.vin}_{self._attr_translation_key}'

    @property
    def available(self):
        return super().available and self.native_value is not None


class VehicleTelemetrySensor(TelemetryMixin, KamereonEntity, SensorEntity):
    """Expose an optional value from an existing vehicle response."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vehicle, key, attribute, api_key, icon, device_class, unit, imperial_distance):
        super().__init__(coordinator, vehicle)
        self._attr_translation_key = key
        self._attribute = attribute
        self._attr_icon = icon
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        if unit == UnitOfLength.KILOMETERS and imperial_distance:
            self._attr_suggested_unit_of_measurement = UnitOfLength.MILES
        self._attr_extra_state_attributes = {'api_key': api_key}
        if attribute == 'model_name':
            self._attr_extra_state_attributes.update(vehicle._vehicle_information)
        elif attribute == 'gps_direction':
            self._attr_extra_state_attributes['interpretation'] = 'Raw API value; unit is unverified.'

    @property
    def icon(self):
        return self._attr_icon

    @property
    def native_value(self):
        value = getattr(self.vehicle, self._attribute, None)
        if self._attribute == 'model_name':
            return value if isinstance(value, str) and value else None
        if self._attribute in ('_ivc_software_version', '_ivi_supplier_software_version'):
            return (value.strip() or None) if isinstance(value, str) else None
        if not _is_number(value):
            return None
        return round(value) if self._attribute == 'battery_level' else value


class BatteryLevelSensor(KamereonEntity, SensorEntity):
    _attr_translation_key = "battery_level"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vehicle):
        KamereonEntity.__init__(self, coordinator, vehicle)

    @property
    def state(self):
        """Return the state."""
        return self.vehicle.battery_level

    @property
    def icon(self):
        """Icon of the sensor. Round up to the nearest 10% icon."""
        nearest = math.ceil((self.state or 0) / 10.0) * 10
        if nearest == 0:
            return "mdi:battery-outline"
        elif nearest == 100:
            return "mdi:battery"
        else:
            return "mdi:battery-" + str(nearest)

    @property
    def device_state_attributes(self):
        """Return device specific state attributes."""
        a = KamereonEntity.device_state_attributes.fget(self)
        a.update({
            'battery_capacity': self.vehicle.battery_capacity,
            'battery_level': self.vehicle.battery_level,
        })
        return a


class InternalTemperatureSensor(KamereonEntity, SensorEntity):
    _attr_translation_key = "internal_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.internal_temperature

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:thermometer"

    @property
    def device_state_attributes(self):
        """Return device specific state attributes."""
        a = KamereonEntity.device_state_attributes.fget(self)
        a.update({
            'battery_capacity': self.vehicle.battery_capacity,
            'battery_bar_level': self.vehicle.battery_bar_level,
        })
        return a


class ExternalTemperatureSensor(KamereonEntity, SensorEntity):
    _attr_translation_key = "external_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.external_temperature

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:thermometer"

    @property
    def device_state_attributes(self):
        """Return device specific state attributes."""
        a = KamereonEntity.device_state_attributes.fget(self)
        a.update({
            'battery_capacity': self.vehicle.battery_capacity,
            'battery_bar_level': self.vehicle.battery_bar_level,
        })
        return a


class RangeSensor(KamereonEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator, vehicle, hvac, imperial_distance):
        if imperial_distance:
            self._attr_suggested_unit_of_measurement = UnitOfLength.MILES

        self._attr_translation_key = "range_ac_on" if hvac else "range_ac_off"
        KamereonEntity.__init__(self, coordinator, vehicle)
        self.hvac = hvac

    @property
    def native_value(self):
        """Return the state."""
        val = getattr(self.vehicle, 'range_hvac_{}'.format(
            'on' if self.hvac else 'off'))
        return val

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:map-marker-distance"


class FuelRangeSensor(KamereonEntity, SensorEntity):
    """Distance the vehicle estimates it can still travel on the fuel it has."""
    _attr_translation_key = "fuel_range"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator, vehicle, imperial_distance):
        if imperial_distance:
            self._attr_suggested_unit_of_measurement = UnitOfLength.MILES
        KamereonEntity.__init__(self, coordinator, vehicle)

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.fuel_autonomy

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:gas-station"


class FuelQuantitySensor(KamereonEntity, SensorEntity):
    """Fuel currently in the tank."""
    _attr_translation_key = "fuel_quantity"
    _attr_device_class = SensorDeviceClass.VOLUME_STORAGE
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.fuel_quantity

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:fuel"


class FuelLevelSensor(KamereonEntity, SensorEntity):
    """Fuel tank level as a percentage.

    There is no fuel equivalent of SensorDeviceClass.BATTERY, so this is a
    plain percentage sensor.
    """
    _attr_translation_key = "fuel_level"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.fuel_level

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:gauge"


class OdometerSensor(KamereonEntity, SensorEntity):
    _attr_translation_key = "odometer"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator, vehicle, imperial_distance):
        if imperial_distance:
            self._attr_suggested_unit_of_measurement = UnitOfLength.MILES

        self._state = None

        KamereonEntity.__init__(self, coordinator, vehicle)

    @callback
    def _handle_coordinator_update(self) -> None:
        new_state = getattr(self.vehicle, "total_mileage")

        # This sometimes goes backwards? So only accept a positive odometer delta
        if new_state is not None and new_state > (self._state or 0):
            self._state = new_state
            self.async_write_ha_state()

    @property
    def native_value(self):
        """Return the state."""
        return self._state

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:counter"


class StatisticSensor(KamereonEntity, SensorEntity):
    def __init__(self, coordinator, vehicle, key, func, translation_key, icon, device_class, unit, precision, imperial_distance=False, state_class=SensorStateClass.TOTAL_INCREASING):
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_suggested_display_precision = precision
        # Needed for long-term statistics. Totals restart every day or month.
        self._attr_state_class = state_class
        if imperial_distance:
            self._attr_suggested_unit_of_measurement = UnitOfLength.MILES
        self._attr_translation_key = translation_key
        self._icon = icon
        self._key = key
        self._lambda = func
        self._state = None
        self._attributes = {}
        KamereonEntity.__init__(self, coordinator, vehicle)

    @property
    def native_value(self):
        """Return the state."""
        return self._state

    @property
    def extra_state_attributes(self):
        """Attributes of the sensor."""
        return self._attributes

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._key not in (self.coordinator.data or {}).get(self.vehicle.vin, {}):
            self._state = None
            self.async_write_ha_state()
            return

        summary = self.coordinator.data[self.vehicle.vin][self._key]

        # No summaries yet: a total is 0, a ratio is unknown
        is_total = self._attr_state_class == SensorStateClass.TOTAL_INCREASING
        if len(summary) == 0:
            self._state = 0 if is_total else None
            self.async_write_ha_state()
            return

        # A value that cannot be computed is unknown. Recording 0 would look
        # like a reset to long-term statistics and count the total twice.
        try:
            self._state = self._lambda(summary[0])
        except (TypeError, ZeroDivisionError):
            self._state = None

        self.async_write_ha_state()

    @property
    def icon(self):
        """Icon of the sensor."""
        return self._icon


class TripTelemetrySensor(TelemetryMixin, StatisticSensor):
    """Use the same current period and reset rules as distance and trip counts."""

    def __init__(self, *args, api_key):
        super().__init__(*args, state_class=SensorStateClass.TOTAL_INCREASING)
        self._attributes = {'api_key': api_key}

    @property
    def extra_state_attributes(self):
        summaries = (self.coordinator.data or {}).get(self.vehicle.vin, {}).get(self._key)
        if not summaries or self.native_value is None:
            return self._attributes
        summary = summaries[0]
        return {**self._attributes, 'period_start': summary.start.isoformat(), 'period_end': summary.end.isoformat()}


class ChargeTimeRequiredSensor(KamereonEntity, SensorEntity):
    _attr_translation_key = "charge_time"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_unit_of_measurement = UnitOfTime.HOURS

    CHARGING_SPEED_NAME = {
        ChargingSpeed.FASTEST: '50kw',
        ChargingSpeed.FAST: '6kw',
        ChargingSpeed.NORMAL: '3kw',
        ChargingSpeed.SLOW: '1kw',
        ChargingSpeed.ADAPTIVE: 'adaptive'
    }

    def __init__(self, coordinator, vehicle, charging_speed):
        self.charging_speed = charging_speed
        self._attr_translation_key = "charge_time_" + self.CHARGING_SPEED_NAME[charging_speed]
        KamereonEntity.__init__(self, coordinator, vehicle)

    @property
    def native_value(self):
        """Return the state."""
        return self.vehicle.charge_time_required_to_full[self.charging_speed]

    @property
    def icon(self):
        """Icon of the sensor."""
        return "mdi:battery-clock"


class TimestampSensor(KamereonEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator, vehicle, attribute, translation_key, icon):
        self._attr_translation_key = translation_key
        self._icon = icon
        KamereonEntity.__init__(self, coordinator, vehicle)
        self.attribute = attribute

    @property
    def icon(self):
        """Icon of the sensor."""
        return self._icon

    @property
    def state(self):
        """Return the state."""
        val = getattr(self.vehicle, self.attribute)
        if val is None:
            return None
        return val.isoformat()

