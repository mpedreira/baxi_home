"""Platform for Remeha Home climate integration."""

from __future__ import annotations
from typing import Any, Callable, Coroutine
import asyncio
import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_HALVES, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from aiohttp import ClientError, ClientResponseError

from .api import RemehaHomeAPI
from .const import DOMAIN
from .coordinator import RemehaHomeUpdateCoordinator

_RETRY_ATTEMPTS = 3
_RETRY_BASE_DELAY = 1.0  # seconds; doubles on each retry (1s, 2s)

_LOGGER = logging.getLogger(__name__)

REMEHA_MODE_TO_HVAC_MODE = {
    "Scheduling": HVACMode.AUTO,
    "TemporaryOverride": HVACMode.AUTO,
    "Manual": HVACMode.HEAT,
    "FrostProtection": HVACMode.OFF,
}

HVAC_MODE_TO_REMEHA_MODE = {
    HVACMode.AUTO: "Scheduling",
    HVACMode.HEAT: "Manual",
    HVACMode.OFF: "FrostProtection",
}

REMEHA_STATUS_TO_HVAC_ACTION = {
    "ProducingHeat": HVACAction.HEATING,
    "RequestingHeat": HVACAction.HEATING,
    "Idle": HVACAction.IDLE,
}

PRESET_INDEX_TO_PRESET_MODE = {
    1: "clock_program_1",
    2: "clock_program_2",
    3: "clock_program_3",
}

PRESET_MODE_TO_PRESET_INDEX = {
    "clock_program_1": 1,
    "clock_program_2": 2,
    "clock_program_3": 3,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Remeha Home climate entity from a config entry."""
    api = hass.data[DOMAIN][entry.entry_id]["api"]
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]

    entities = []
    for appliance in coordinator.data["appliances"]:
        for climate_zone in appliance["climateZones"]:
            climate_zone_id = climate_zone["climateZoneId"]
            entities.append(RemehaHomeClimateEntity(api, coordinator, climate_zone_id))

    async_add_entities(entities)


class RemehaHomeClimateEntity(CoordinatorEntity, ClimateEntity):
    """Climate entity representing a Remeha Home climate zone."""

    _enable_turn_on_off_backwards_compatibility = False
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = PRECISION_HALVES
    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "remeha_home"

    def __init__(
        self,
        api: RemehaHomeAPI,
        coordinator: RemehaHomeUpdateCoordinator,
        climate_zone_id: str,
    ) -> None:
        """Create a Remeha Home climate entity."""
        super().__init__(coordinator)
        self.api = api
        self.coordinator = coordinator
        self.climate_zone_id = climate_zone_id

        self._attr_unique_id = "_".join([DOMAIN, self.climate_zone_id])

    async def _async_call_with_retry(
        self, coro_factory: Callable[[], Coroutine]
    ) -> None:
        """Call an API coroutine with automatic retries on transient errors.

        ``coro_factory`` must be a zero-argument callable that returns a fresh
        coroutine on every call (coroutines cannot be awaited more than once).
        Raises ``HomeAssistantError`` if all attempts fail.
        """
        last_exc: Exception | None = None
        delay = _RETRY_BASE_DELAY
        for attempt in range(1, _RETRY_ATTEMPTS + 1):
            try:
                await coro_factory()
                return
            except (ClientError, asyncio.TimeoutError, OSError) as err:
                # 4xx errors (except 424) are client-side faults; retrying won't help.
                # 424 "Failed Dependency" means the backend couldn't reach the device
                # hardware — it is transient and should be retried.
                if (
                    isinstance(err, ClientResponseError)
                    and err.status < 500
                    and err.status != 424
                ):
                    raise HomeAssistantError(
                        f"Error en la API de Baxi ({err.status}): {err.message}"
                    ) from err
                last_exc = err
                if attempt < _RETRY_ATTEMPTS:
                    _LOGGER.warning(
                        "Baxi API call failed (attempt %d/%d), retrying in %.0fs: %s",
                        attempt,
                        _RETRY_ATTEMPTS,
                        delay,
                        err,
                    )
                    await asyncio.sleep(delay)
                    delay *= 2
                else:
                    _LOGGER.error(
                        "Baxi API call failed after %d attempts: %s",
                        _RETRY_ATTEMPTS,
                        err,
                    )
        raise HomeAssistantError(
            f"Error al conectar con la API de Baxi tras {_RETRY_ATTEMPTS} intentos: {last_exc}"
        ) from last_exc

    @property
    def available(self) -> bool:
        """Return True only when the coordinator has data and the appliance is online."""
        return super().available and self.coordinator.is_online(self.climate_zone_id)

    @property
    def _data(self) -> dict:
        """Return the climate zone information from the coordinator."""
        return self.coordinator.get_by_id(self.climate_zone_id)

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for this device."""
        return self.coordinator.get_device_info(self.climate_zone_id)

    @property
    def current_temperature(self) -> float | None:
        """Return the current temperature."""
        return self._data["roomTemperature"]

    @property
    def target_temperature(self) -> float | None:
        """Return the target temperature."""
        if self.hvac_mode == HVACMode.OFF:
            return None
        return self._data["setPoint"]

    @property
    def min_temp(self) -> float:
        """Return the minimum temperature."""
        return self._data["setPointMin"]

    @property
    def max_temp(self) -> float:
        """Return the maximum temperature."""
        return self._data["setPointMax"]

    @property
    def hvac_mode(self) -> HVACMode | str | None:
        """Return hvac target hvac state."""
        mode = self._data["zoneMode"]
        return REMEHA_MODE_TO_HVAC_MODE.get(mode)

    @property
    def hvac_modes(self) -> list[HVACMode] | list[str]:
        """Return the list of available operation modes."""
        return [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]

    @property
    def hvac_action(self) -> HVACAction | str | None:
        """Return hvac action."""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF

        action = self._data["activeComfortDemand"]
        return REMEHA_STATUS_TO_HVAC_ACTION.get(action)

    @property
    def preset_mode(self) -> str | None:
        """Return the preset mode."""
        if self.hvac_mode == HVACMode.OFF:
            return "anti_frost"
        if self.hvac_mode == HVACMode.HEAT:
            return "manual"
        return PRESET_INDEX_TO_PRESET_MODE[
            self._data["activeHeatingClimateTimeProgramNumber"]
        ]

    @property
    def preset_modes(self) -> list[str]:
        """Return the list of available presets."""
        return list(PRESET_INDEX_TO_PRESET_MODE.values())

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            _LOGGER.debug("Setting temperature to %f", temperature)
            if self.hvac_mode == HVACMode.OFF:
                return
            if self.hvac_mode == HVACMode.AUTO:
                await self._async_call_with_retry(
                    lambda: self.api.async_set_temporary_override(
                        self.climate_zone_id, temperature
                    )
                )
            elif self.hvac_mode == HVACMode.HEAT:
                await self._async_call_with_retry(
                    lambda: self.api.async_set_manual(self.climate_zone_id, temperature)
                )

            await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new operation mode."""
        _LOGGER.debug("Setting operation mode to %s", hvac_mode)

        # Optimistic update — save previous value so we can revert on failure
        previous_zone_mode = self._data["zoneMode"]
        self._data["zoneMode"] = HVAC_MODE_TO_REMEHA_MODE.get(hvac_mode)
        self.async_write_ha_state()

        if hvac_mode == HVACMode.AUTO:
            heating_program = self._data["activeHeatingClimateTimeProgramNumber"]
            coro_factory = lambda: self.api.async_set_schedule(
                self.climate_zone_id, heating_program
            )
        elif hvac_mode == HVACMode.HEAT:
            setpoint = self._data["setPoint"]
            coro_factory = lambda: self.api.async_set_manual(
                self.climate_zone_id, setpoint
            )
        elif hvac_mode == HVACMode.OFF:
            coro_factory = lambda: self.api.async_set_off(self.climate_zone_id)
        else:
            self._data["zoneMode"] = previous_zone_mode
            self.async_write_ha_state()
            raise NotImplementedError()

        try:
            await self._async_call_with_retry(coro_factory)
        except HomeAssistantError:
            # Revert optimistic state so the UI shows the real (unchanged) mode
            self._data["zoneMode"] = previous_zone_mode
            self.async_write_ha_state()
            raise

        await self.coordinator.async_request_refresh()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set new preset mode."""
        _LOGGER.debug("Setting preset mode to %s", preset_mode)

        if preset_mode not in PRESET_MODE_TO_PRESET_INDEX:
            _LOGGER.error("Trying to set unknown preset mode %s", preset_mode)
            return

        target_preset = PRESET_MODE_TO_PRESET_INDEX[preset_mode]
        previous_hvac_mode = self.hvac_mode

        # Optimistic update — save previous values so we can revert on failure
        previous_zone_mode = self._data["zoneMode"]
        previous_program = self._data["activeHeatingClimateTimeProgramNumber"]
        self._data["zoneMode"] = HVAC_MODE_TO_REMEHA_MODE.get(HVACMode.AUTO)
        self._data["activeHeatingClimateTimeProgramNumber"] = target_preset
        self.async_write_ha_state()

        try:
            # Switch the selected heating time program
            await self._async_call_with_retry(
                lambda: self.api.async_activate_heating_time_program(
                    self.climate_zone_id, target_preset
                )
            )
            # Automatically make sure the mode is set to schedule
            if previous_hvac_mode != HVACMode.AUTO:
                await self._async_call_with_retry(
                    lambda: self.api.async_set_schedule(self.climate_zone_id, target_preset)
                )
        except HomeAssistantError:
            # Revert optimistic state so the UI shows the real (unchanged) values
            self._data["zoneMode"] = previous_zone_mode
            self._data["activeHeatingClimateTimeProgramNumber"] = previous_program
            self.async_write_ha_state()
            raise

        await self.coordinator.async_request_refresh()
