"""Coordinator for fetching the Remeha Home data."""

from datetime import datetime, timedelta
import logging

import asyncio
from aiohttp.client_exceptions import (
    ClientConnectorDNSError,
    ClientConnectorError,
    ClientError,
    ClientResponseError,
)

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.exceptions import ConfigEntryAuthFailed

from .api import RemehaHomeAPI
from .const import DOMAIN, MAX_CONSECUTIVE_ERRORS, ERROR_WARNING_THRESHOLD

_LOGGER = logging.getLogger(__name__)


class RemehaHomeUpdateCoordinator(DataUpdateCoordinator):
    """Remeha Home update coordinator."""

    def __init__(self, hass: HomeAssistant, api: RemehaHomeAPI) -> None:
        """Initialize Remeha Home update coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=60),
        )
        self.api = api
        self.items: dict = {}
        self.device_info: dict = {}
        self.technical_info: dict = {}
        self.appliance_consumption_data: dict = {}
        self.appliance_last_consumption_data_update: dict = {}

        # Resilience tracking
        self._consecutive_errors: int = 0

    async def _async_update_data(self):
        """Fetch data from API endpoint.

        Transient network errors (DNS timeouts, connection errors, HTTP errors
        other than 401) are absorbed for up to MAX_CONSECUTIVE_ERRORS consecutive
        polls by returning the last successfully fetched payload. This prevents
        entity flapping during temporary API outages.

        A 401 response always raises ConfigEntryAuthFailed immediately so that
        Home Assistant triggers the re-auth flow without delay.
        """
        try:
            data = await self.api.async_get_dashboard()
        except ClientResponseError as err:
            if err.status == 401:
                # Auth failures are never transient — trigger reauth immediately.
                raise ConfigEntryAuthFailed(
                    "Baxi API returned 401 Unauthorized"
                ) from err
            return self._handle_transient_error(
                f"HTTP {err.status} from Baxi API: {err.message}", err
            )
        except ClientConnectorDNSError as err:
            return self._handle_transient_error(
                f"DNS resolution failed for Baxi API: {err}", err
            )
        except ClientConnectorError as err:
            return self._handle_transient_error(
                f"Connection error to Baxi API: {err}", err
            )
        except asyncio.TimeoutError as err:
            return self._handle_transient_error(
                "Timeout fetching Baxi API data", err
            )
        except ClientError as err:
            return self._handle_transient_error(
                f"Network error fetching Baxi API data: {err}", err
            )
        except OSError as err:
            return self._handle_transient_error(
                f"OS/network error fetching Baxi API data: {err}", err
            )

        # ── Successful fetch ───────────────────────────────────────────────
        if self._consecutive_errors > 0:
            _LOGGER.info(
                "Baxi API connection recovered after %d consecutive error(s)",
                self._consecutive_errors,
            )
        self._consecutive_errors = 0

        _LOGGER.debug("Requested dashboard information: %s", data)

        await self._process_dashboard_data(data)
        return data

    # ------------------------------------------------------------------
    # Error handling helpers
    # ------------------------------------------------------------------

    def _handle_transient_error(self, message: str, exc: Exception):
        """Handle a transient network/API error.

        Increments the consecutive error counter and either returns the
        last cached payload (keeping entities available) or raises
        UpdateFailed once the grace period is exceeded.
        """
        self._consecutive_errors += 1

        # Decide log level to avoid spamming the HA log.
        if self._consecutive_errors == 1:
            _LOGGER.warning(
                "Transient error fetching baxi_home data "
                "(error 1/%d, keeping last state): %s",
                MAX_CONSECUTIVE_ERRORS,
                message,
            )
        elif self._consecutive_errors == ERROR_WARNING_THRESHOLD:
            _LOGGER.warning(
                "Still failing to fetch baxi_home data "
                "(%d/%d consecutive errors, keeping last state): %s",
                self._consecutive_errors,
                MAX_CONSECUTIVE_ERRORS,
                message,
            )
        elif self._consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
            _LOGGER.error(
                "baxi_home has exceeded the grace period "
                "(%d/%d consecutive errors); marking entities unavailable. Last error: %s",
                self._consecutive_errors,
                MAX_CONSECUTIVE_ERRORS,
                message,
            )
            raise UpdateFailed(message) from exc
        else:
            _LOGGER.debug(
                "Transient error fetching baxi_home data "
                "(%d/%d consecutive errors, keeping last state): %s",
                self._consecutive_errors,
                MAX_CONSECUTIVE_ERRORS,
                message,
            )

        # No cached data available (first-ever fetch failed) → cannot continue.
        if self.data is None:
            raise UpdateFailed(
                f"No cached data available and API is unreachable: {message}"
            ) from exc

        # Return the last successfully fetched payload unchanged.  The base
        # coordinator will assign self.data = <returned value> which is a no-op,
        # and last_update_success stays True → entities remain available.
        return self.data

    # ------------------------------------------------------------------
    # Data processing
    # ------------------------------------------------------------------

    async def _process_dashboard_data(self, data: dict) -> None:
        """Update internal lookup tables from a freshly fetched dashboard payload."""
        now = datetime.now()

        for appliance in data["appliances"]:
            appliance_id = appliance["applianceId"]
            appliance_online = (
                appliance.get("applianceOnline", True)
                and appliance.get("applianceConnectionStatus", "Connected") == "Connected"
            )
            if not appliance_online:
                _LOGGER.warning(
                    "Appliance %s is offline (applianceOnline=%s, connectionStatus=%s)",
                    appliance_id,
                    appliance.get("applianceOnline"),
                    appliance.get("applianceConnectionStatus"),
                )
            appliance["_applianceOnline"] = appliance_online
            self.items[appliance_id] = appliance

            # Fetch appliance technical info once per appliance lifetime.
            if appliance_id not in self.technical_info:
                try:
                    self.technical_info[appliance_id] = (
                        await self.api.async_get_appliance_technical_information(
                            appliance_id
                        )
                    )
                    _LOGGER.debug(
                        "Requested technical information for appliance %s: %s",
                        appliance_id,
                        self.technical_info[appliance_id],
                    )
                except (ClientError, asyncio.TimeoutError, OSError) as err:
                    _LOGGER.warning(
                        "Failed to fetch technical info for appliance %s: %s",
                        appliance_id,
                        err,
                    )
                    self.technical_info[appliance_id] = {
                        "applianceName": "Unknown",
                        "internetConnectedGateways": [],
                    }

            # Update consumption data at most every ~15 minutes.
            needs_consumption_update = (
                appliance_id not in self.appliance_last_consumption_data_update
            ) or (
                now - self.appliance_last_consumption_data_update[appliance_id]
                >= timedelta(minutes=14, seconds=45)
            )

            if needs_consumption_update:
                try:
                    consumption_data = (
                        await self.api.async_get_consumption_data_for_today(
                            appliance_id
                        )
                    )
                    _LOGGER.debug(
                        "Requested consumption data for appliance %s: %s",
                        appliance_id,
                        consumption_data,
                    )

                    if len(consumption_data["data"]) > 0:
                        self.appliance_consumption_data[appliance_id] = (
                            consumption_data["data"][0]
                        )
                    else:
                        _LOGGER.warning(
                            "No consumption data found for appliance %s", appliance_id
                        )
                        self.appliance_consumption_data[appliance_id] = (
                            _empty_consumption()
                        )

                    self.appliance_last_consumption_data_update[appliance_id] = now
                except ClientResponseError as err:
                    _LOGGER.warning(
                        "Failed to request consumption data for appliance %s: %s",
                        appliance_id,
                        err,
                    )

            appliance["consumptionData"] = self.appliance_consumption_data.get(
                appliance_id, _empty_consumption()
            )

            self.device_info[appliance_id] = DeviceInfo(
                identifiers={(DOMAIN, appliance_id)},
                name=appliance["houseName"],
                manufacturer="Remeha",
                model=self.technical_info[appliance_id].get("applianceName", "Unknown"),
            )

            for climate_zone in appliance["climateZones"]:
                climate_zone_id = climate_zone["climateZoneId"]
                gateways = self.technical_info[appliance_id].get(
                    "internetConnectedGateways", []
                )

                if len(gateways) > 1:
                    _LOGGER.warning(
                        "Appliance %s has more than one gateway, using the first one",
                        appliance_id,
                    )

                gateway_info = (
                    gateways[0]
                    if gateways
                    else {
                        "name": "Unknown",
                        "hardwareVersion": "Unknown",
                        "softwareVersion": "Unknown",
                    }
                )

                climate_zone["_applianceOnline"] = appliance_online
                self.items[climate_zone_id] = climate_zone
                self.device_info[climate_zone_id] = DeviceInfo(
                    identifiers={(DOMAIN, climate_zone_id)},
                    name=climate_zone["name"],
                    manufacturer="Remeha",
                    model=gateway_info.get("name", "Unknown"),
                    hw_version=gateway_info.get("hardwareVersion", "Unknown"),
                    sw_version=gateway_info.get("softwareVersion", "Unknown"),
                    via_device=(DOMAIN, appliance_id),
                )

            for hot_water_zone in appliance["hotWaterZones"]:
                hot_water_zone_id = hot_water_zone["hotWaterZoneId"]
                hot_water_zone["_applianceOnline"] = appliance_online
                self.items[hot_water_zone_id] = hot_water_zone
                self.device_info[hot_water_zone_id] = DeviceInfo(
                    identifiers={(DOMAIN, hot_water_zone_id)},
                    name=hot_water_zone["name"],
                    manufacturer="Remeha",
                    model="Hot Water Zone",
                    via_device=(DOMAIN, appliance_id),
                )

    # ------------------------------------------------------------------
    # Public accessors
    # ------------------------------------------------------------------

    def get_by_id(self, item_id: str):
        """Return item with the specified item id."""
        return self.items.get(item_id)

    def get_device_info(self, item_id: str):
        """Return device info for the item with the specified id."""
        return self.device_info.get(item_id)

    def is_online(self, item_id: str) -> bool:
        """Return True if the item exists and its parent appliance is online."""
        item = self.items.get(item_id)
        if item is None:
            return False
        return item.get("_applianceOnline", True)


def _empty_consumption() -> dict:
    """Return a zeroed-out consumption data dict."""
    return {
        "heatingEnergyConsumed": 0.0,
        "hotWaterEnergyConsumed": 0.0,
        "coolingEnergyConsumed": 0.0,
        "heatingEnergyDelivered": 0.0,
        "hotWaterEnergyDelivered": 0.0,
        "coolingEnergyDelivered": 0.0,
    }
