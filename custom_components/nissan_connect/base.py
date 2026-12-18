from homeassistant.helpers.entity import Entity, DeviceInfo
from homeassistant.core import callback
from .const import DOMAIN


@callback
def async_discover_entities(entry, coordinator, vehicles, async_add_entities, discover, initial=()):
    """Add entities once, including fields first seen after a failed or partial fetch."""
    seen = set()

    @callback
    def add_new(entities=()):
        pending = list(entities)
        for vehicle in vehicles.values():
            def add(entity_class, *args):
                # Constructor arguments identify the field, wheel or timer slot.
                key = (vehicle.vin, entity_class, args)
                if key not in seen:
                    pending.append(entity_class(coordinator, vehicle, *args))
                    seen.add(key)

            discover(vehicle, add)
        if pending:
            async_add_entities(pending, update_before_add=True)

    add_new(initial)
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class KamereonEntity(Entity):
    """Base class for all Kamereon car entities."""

    _attr_has_entity_name = True

    def __init__(self, cooordinator, vehicle):
        """Initialize the entity."""
        self.vehicle = vehicle
        self.coordinator = cooordinator

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_listener(
                self._handle_coordinator_update, None
            )
        )
    
    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self):
        """Unavailable while the last update of this vehicle failed."""
        return (
            self.coordinator.last_update_success
            and self.vehicle.vin not in self.coordinator.failed_vins
        )

    @property
    def icon(self):
        """Return the icon."""
        return 'mdi:car'

    @property
    def _vehicle_name(self):
        return self.vehicle.nickname or self.vehicle.model_name

    @property
    def unique_id(self):
        """Return unique ID of the entity."""
        # New unique ID format for multiple cars and multiple accounts
        if self.vehicle.session.unique_id:
            return f"{self.vehicle.session.unique_id}_{self.vehicle.vin}_{self._attr_translation_key}"

        return f"{self._vehicle_name}_{self._attr_translation_key}"

    @property
    def device_info(self):
        return DeviceInfo(
            identifiers={(DOMAIN, self.vehicle.vin)},
            name=self.vehicle.nickname or self.vehicle.model_name,
            manufacturer=self.vehicle.session.tenant.capitalize(),
            model=f"{self.vehicle.model_year} {self.vehicle.model_name}",
            hw_version=self.vehicle.model_code,
            serial_number=self.vehicle.vin,
        )
