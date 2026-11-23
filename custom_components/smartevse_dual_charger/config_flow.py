"""Config flow for SmartEVSE Dual Charger."""

from __future__ import annotations

import ipaddress
import json
import math
import re
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_CHARGE_POLICY_DEFAULT,
    CONF_CURRENTS_PUSH_INTERVAL,
    CONF_DUTY_CYCLE_MINUTES,
    CONF_EV_METER_EXPORT_ACTIVE_ENERGY_ENTITY,
    CONF_EV_METER_IMPORT_ACTIVE_ENERGY_ENTITY,
    CONF_EV_METER_IMPORT_ACTIVE_POWER_ENTITY,
    CONF_EV_METER_L1_ENTITY,
    CONF_EV_METER_L2_ENTITY,
    CONF_EV_METER_L3_ENTITY,
    CONF_EV_METER_PUSH_INTERVAL,
    CONF_MAINS_L1_ENTITY,
    CONF_MAINS_L2_ENTITY,
    CONF_MAINS_L3_ENTITY,
    CONF_NOTIFY_ON_SCHEDULE_WINDOW,
    CONF_SCHEDULE_NOTIFICATION_SERVICE,
    CONF_SCHEDULE_NOTIFICATION_TARGETS,
    CONF_SCHEDULE_REMINDER_MINUTES,
    CONF_PRICE_SENSOR_ENTITY,
    CONF_PUSH_CURRENTS,
    CONF_PUSH_EV_METER,
    CONF_PUSH_WLED,
    CONF_RECREATE_WLED_PRESETS,
    CONF_SCHEDULE_ENTITY,
    CONF_SMARTEVSE_1_BASE_URL,
    CONF_SMARTEVSE_2_BASE_URL,
    CONF_UPDATE_INTERVAL,
    CONF_VEHICLE_1_BATTERY_CAPACITY_KWH,
    CONF_VEHICLE_1_BATTERY_ENTITY,
    CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY,
    CONF_VEHICLE_1_NAME,
    CONF_VEHICLE_2_BATTERY_CAPACITY_KWH,
    CONF_VEHICLE_2_BATTERY_ENTITY,
    CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY,
    CONF_VEHICLE_2_NAME,
    CONF_WLED_URL,
    CONF_WLED_LED_COUNT,
    CONF_WLED_LED_OFFSET,
    CONF_WLED_PRESETS_JSON,
    DEFAULT_BATTERY_CAPACITY_KWH,
    DEFAULT_CHARGE_POLICY,
    DEFAULT_CURRENTS_PUSH_INTERVAL,
    DEFAULT_DUTY_CYCLE_MINUTES,
    DEFAULT_EV_METER_PUSH_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_NOTIFY_ON_SCHEDULE_WINDOW,
    DEFAULT_SCHEDULE_REMINDER_MINUTES,
    DEFAULT_PUSH_CURRENTS,
    DEFAULT_PUSH_EV_METER,
    DEFAULT_PUSH_WLED,
    DEFAULT_UPDATE_INTERVAL,
    DEFAULT_VEHICLE_1_NAME,
    DEFAULT_VEHICLE_2_NAME,
    DEFAULT_WLED_LED_COUNT,
    DEFAULT_WLED_LED_OFFSET,
    DOMAIN,
    LOGGER,
)
from .naming import charge_policy_select_options, normalize_vehicle_name
from .schedule_reminders import validate_notification_options
from .wled import (
    WLEDPresetError,
    async_recreate_wled_assets,
    build_default_presets_json,
    normalize_wled_base_url,
)

CONF_SETUP_WLED = "setup_wled"
# Addresses the reconfigure step may change in the existing entry.
ADDRESS_KEYS = (CONF_SMARTEVSE_1_BASE_URL, CONF_SMARTEVSE_2_BASE_URL, CONF_WLED_URL)
_DNS_LABEL = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)")
# Usable battery capacity override for Intelligent charging: 0 = automatic,
# otherwise a realistic car battery size.
BATTERY_CAPACITY_OPTION_KEYS = (CONF_VEHICLE_1_BATTERY_CAPACITY_KWH, CONF_VEHICLE_2_BATTERY_CAPACITY_KWH)
BATTERY_CAPACITY_MIN_KWH = 10.0
BATTERY_CAPACITY_MAX_KWH = 300.0
CONFIG_DEFAULTS: dict[str, Any] = {
    CONF_NAME: DEFAULT_NAME,
    CONF_VEHICLE_1_NAME: DEFAULT_VEHICLE_1_NAME,
    CONF_VEHICLE_2_NAME: DEFAULT_VEHICLE_2_NAME,
    CONF_VEHICLE_1_BATTERY_ENTITY: "sensor.volvo_xc40_battery",
    CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY: "sensor.volvo_xc40_charging_connection_status",
    CONF_VEHICLE_2_BATTERY_ENTITY: "sensor.volvo_ex30_battery",
    CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY: "sensor.volvo_ex30_charging_connection_status",
    CONF_SMARTEVSE_1_BASE_URL: "192.168.20.242",
    CONF_SMARTEVSE_2_BASE_URL: "192.168.20.44",
    CONF_WLED_URL: "192.168.20.81",
    CONF_MAINS_L1_ENTITY: "sensor.shelly_pro_3em_1_phase_a_current",
    CONF_MAINS_L2_ENTITY: "sensor.shelly_pro_3em_1_phase_b_current",
    CONF_MAINS_L3_ENTITY: "sensor.shelly_pro_3em_1_phase_c_current",
    CONF_EV_METER_L1_ENTITY: "sensor.shelly_pro_3em_2_phase_a_current",
    CONF_EV_METER_L2_ENTITY: "sensor.shelly_pro_3em_2_phase_b_current",
    CONF_EV_METER_L3_ENTITY: "sensor.shelly_pro_3em_2_phase_c_current",
    CONF_EV_METER_IMPORT_ACTIVE_POWER_ENTITY: "sensor.shelly_pro_3em_2_total_active_power",
    CONF_EV_METER_IMPORT_ACTIVE_ENERGY_ENTITY: "sensor.shelly_pro_3em_2_total_active_energy",
    CONF_EV_METER_EXPORT_ACTIVE_ENERGY_ENTITY: "sensor.shelly_pro_3em_2_total_active_returned_energy",
    CONF_PRICE_SENSOR_ENTITY: "sensor.real_electricity_price_current_price",
    CONF_SCHEDULE_ENTITY: "schedule.charge_schedule",
}


def _entity_selector(domain: str) -> selector.EntitySelector:
    """Return an entity selector for one domain."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            domain=domain,
            multiple=False,
        )
    )


def _valid_host(host: str) -> bool:
    """True for an IPv4/IPv6 address or an RFC 1123 DNS name."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return True
    name = host.removesuffix(".")
    if not name or len(name) > 253:
        return False
    labels = name.split(".")
    # A name made only of numbers is a mistyped IPv4 address (192.168.20.300).
    if all(label.isdigit() for label in labels):
        return False
    return all(_DNS_LABEL.fullmatch(label) for label in labels)


def _url_or_host(value: Any) -> str:
    """Validate an IP address, DNS name or http(s) URL to one device.

    Raises only vol.Invalid, so a bad address is a form error and never a crash.
    """
    if not isinstance(value, str):
        raise vol.Invalid("invalid_url")
    normalized = value.strip()
    if not normalized:
        raise vol.Invalid("empty")
    if any(char.isspace() for char in normalized):
        raise vol.Invalid("invalid_url")
    try:
        parsed = urlparse(normalized if "://" in normalized else f"http://{normalized}")
        host = parsed.hostname
        parsed.port  # noqa: B018 - raises ValueError for a port outside 0-65535
    except ValueError as err:
        raise vol.Invalid("invalid_url") from err
    if parsed.scheme not in ("http", "https") or not host or not _valid_host(host):
        raise vol.Invalid("invalid_url")
    if parsed.port == 0 or parsed.username is not None or parsed.password is not None:
        raise vol.Invalid("invalid_url")
    if parsed.query or parsed.fragment or parsed.params:
        raise vol.Invalid("invalid_url")
    return normalized


def _wled_url_or_host(value: Any) -> str:
    """Validate and normalize a WLED URL/IP to its base URL."""
    return normalize_wled_base_url(_url_or_host(value)).removesuffix("/")


def _address_marker(key: str, default: Any, *, required: bool = True) -> vol.Marker:
    """Schema key of one device address field (setup and reconfigure forms).

    The field itself is always a plain TextSelector.
    """
    marker = vol.Required if required else vol.Optional
    return marker(key, default="" if default is None else str(default))


def _parse_presets_json(value: str) -> dict[str, Any]:
    """Validate presets.json text and return parsed JSON."""
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as err:
        raise vol.Invalid("invalid_json") from err
    if not isinstance(payload, dict):
        raise vol.Invalid("invalid_json")
    return payload


def _battery_capacity_kwh(value: Any) -> float:
    """Validate a battery-capacity option: 0 (automatic) or 10-300 kWh."""
    if value is None or value == "":
        return float(DEFAULT_BATTERY_CAPACITY_KWH)
    if isinstance(value, bool):
        raise vol.Invalid("invalid_battery_capacity")
    try:
        capacity = float(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid("invalid_battery_capacity") from err
    if capacity == 0:
        return 0.0
    if not BATTERY_CAPACITY_MIN_KWH <= capacity <= BATTERY_CAPACITY_MAX_KWH:
        raise vol.Invalid("invalid_battery_capacity")
    return round(capacity, 1)


def _battery_capacity_default(values: dict[str, Any], key: str) -> float:
    """Selector-friendly default for a battery-capacity option (0 = automatic).

    A rejected value is shown again as typed when it fits the selector range.
    """
    value = values.get(key, DEFAULT_BATTERY_CAPACITY_KWH)
    if isinstance(value, bool):
        return float(DEFAULT_BATTERY_CAPACITY_KWH)
    try:
        capacity = float(value)
    except (TypeError, ValueError):
        return float(DEFAULT_BATTERY_CAPACITY_KWH)
    if not math.isfinite(capacity) or not 0 <= capacity <= BATTERY_CAPACITY_MAX_KWH:
        return float(DEFAULT_BATTERY_CAPACITY_KWH)
    return capacity


def _battery_capacity_selector() -> selector.NumberSelector:
    """Box input for a usable battery capacity in kWh."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=BATTERY_CAPACITY_MAX_KWH,
            step=0.1,
            mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement="kWh",
        )
    )


def _optional_entity_default(values: dict[str, Any], key: str) -> str | None:
    """Return a selector-friendly default for optional entity fields."""
    value = values.get(key)
    return value or None


class SmartEVSEDualChargerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a SmartEVSE Dual Charger config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow state."""
        self._progress_task = None
        self._pending_user_input: dict[str, Any] | None = None
        self._pending_wled_input: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Handle the infrastructure/controller step."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                form_data = dict(user_input)
                form_data[CONF_SMARTEVSE_1_BASE_URL] = _url_or_host(form_data[CONF_SMARTEVSE_1_BASE_URL])
                form_data[CONF_SMARTEVSE_2_BASE_URL] = _url_or_host(form_data[CONF_SMARTEVSE_2_BASE_URL])
                self._pending_user_input = form_data
                return await self.async_step_vehicles()
            except vol.Invalid:
                errors["base"] = "invalid_url"

        return self.async_show_form(
            step_id="user",
            data_schema=self._build_user_schema(user_input),
            errors=errors,
        )

    async def async_step_vehicles(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Handle the known-vehicle mapping step."""
        if self._pending_user_input is None:
            return await self.async_step_user()

        if user_input is not None:
            vehicle_data = dict(user_input)
            vehicle_data[CONF_VEHICLE_1_NAME] = normalize_vehicle_name(
                str(vehicle_data.get(CONF_VEHICLE_1_NAME, "")),
                DEFAULT_VEHICLE_1_NAME,
            )
            vehicle_data[CONF_VEHICLE_2_NAME] = normalize_vehicle_name(
                str(vehicle_data.get(CONF_VEHICLE_2_NAME, "")),
                DEFAULT_VEHICLE_2_NAME,
            )
            pending_data = {**self._pending_user_input, **vehicle_data}
            setup_wled = bool(pending_data.get(CONF_SETUP_WLED, False))
            self._pending_user_input = pending_data
            if setup_wled:
                self._pending_wled_input = {
                    CONF_WLED_URL: CONFIG_DEFAULTS[CONF_WLED_URL],
                    CONF_WLED_LED_COUNT: DEFAULT_WLED_LED_COUNT,
                    CONF_WLED_LED_OFFSET: DEFAULT_WLED_LED_OFFSET,
                    CONF_WLED_PRESETS_JSON: build_default_presets_json(),
                }
                return await self.async_step_wled()

            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            entry_data = dict(self._pending_user_input)
            entry_data.pop(CONF_SETUP_WLED, None)
            self._pending_user_input = None
            return self.async_create_entry(
                title=entry_data[CONF_NAME],
                data=entry_data,
            )

        merged_input = {
            **CONFIG_DEFAULTS,
            **(self._pending_user_input or {}),
        }
        return self.async_show_form(
            step_id="vehicles",
            data_schema=self._build_vehicle_schema(merged_input),
            errors={},
        )

    async def async_step_wled(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure and optionally rebuild WLED assets."""
        if self._progress_task is not None:
            if not self._progress_task.done():
                return self.async_show_progress(
                    step_id="wled",
                    progress_action=CONF_RECREATE_WLED_PRESETS,
                    progress_task=self._progress_task,
                )
            return self.async_show_progress_done(next_step_id="finish_user_wled")

        if self._pending_user_input is None:
            return await self.async_step_user()

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                wled_data = self._normalize_wled_input(user_input)
                self._pending_wled_input = dict(user_input)
                presets_payload = _parse_presets_json(wled_data[CONF_WLED_PRESETS_JSON])
                self._progress_task = self.hass.async_create_task(
                    async_recreate_wled_assets(
                        self.hass,
                        wled_data[CONF_WLED_URL],
                        led_count=wled_data[CONF_WLED_LED_COUNT],
                        led_offset=wled_data[CONF_WLED_LED_OFFSET],
                        presets_payload=presets_payload,
                    )
                )
                return self.async_show_progress(
                    step_id="wled",
                    progress_action=CONF_RECREATE_WLED_PRESETS,
                    progress_task=self._progress_task,
                )
            except vol.Invalid as err:
                errors["base"] = str(err) if str(err) else "invalid_url"

        return self.async_show_form(
            step_id="wled",
            data_schema=self._build_wled_schema(user_input or self._pending_wled_input),
            errors=errors,
        )

    async def async_step_finish_user_wled(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Finish the WLED preset recreation task before creating the entry."""
        assert user_input is None
        progress_task = self._progress_task
        pending_user_input = self._pending_user_input
        pending_wled_input = self._pending_wled_input
        self._progress_task = None

        if progress_task is None or pending_user_input is None:
            return await self.async_step_user()

        try:
            await progress_task
        except WLEDPresetError as err:
            LOGGER.warning("WLED preset recreation failed during initial setup: %s", err)
            values = dict(pending_wled_input or {})
            return self.async_show_form(
                step_id="wled",
                data_schema=self._build_wled_schema(values),
                errors={"base": "wled_preset_setup_failed"},
            )
        except Exception:
            LOGGER.exception("Unexpected error during initial WLED preset recreation")
            values = dict(pending_wled_input or {})
            return self.async_show_form(
                step_id="wled",
                data_schema=self._build_wled_schema(values),
                errors={"base": "wled_preset_setup_failed"},
            )

        if pending_wled_input is not None:
            pending_user_input = {
                **pending_user_input,
                **self._normalize_wled_input(pending_wled_input),
            }
        pending_user_input.pop(CONF_SETUP_WLED, None)

        self._pending_user_input = None
        self._pending_wled_input = None
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=pending_user_input[CONF_NAME],
            data=pending_user_input,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Change the charger and WLED addresses of the existing entry in place.

        Only the three address keys in entry.data change; the entry ID, unique ID,
        options and entry-scoped stores stay, and the entry is reloaded.
        """
        entry = self._get_reconfigure_entry()
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_mismatch()
        # WLED is optional at setup: then the field may stay blank. Once configured,
        # an address is required (this form does not turn WLED off).
        wled_required = bool(entry.data.get(CONF_WLED_URL))

        errors: dict[str, str] = {}
        if user_input is not None:
            data_updates: dict[str, Any] = {}
            for key in (CONF_SMARTEVSE_1_BASE_URL, CONF_SMARTEVSE_2_BASE_URL):
                try:
                    data_updates[key] = _url_or_host(user_input.get(key, ""))
                except vol.Invalid:
                    errors[key] = "invalid_address"
            wled_input = str(user_input.get(CONF_WLED_URL) or "").strip()
            if wled_input or wled_required:
                try:
                    data_updates[CONF_WLED_URL] = _wled_url_or_host(wled_input)
                except vol.Invalid:
                    errors[CONF_WLED_URL] = "invalid_address"
            if not errors:
                LOGGER.info("Reconfiguring SmartEVSE Dual Charger addresses for entry %s", entry.entry_id)
                return self.async_update_reload_and_abort(entry, data_updates=data_updates)

        values = {**entry.data, **(user_input or {})}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._build_reconfigure_schema(values, wled_required=wled_required),
            errors=errors,
            description_placeholders={
                "wled_led_count": str(entry.data.get(CONF_WLED_LED_COUNT, "—")),
                "wled_led_offset": str(entry.data.get(CONF_WLED_LED_OFFSET, "—")),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        """Return the options flow."""
        return SmartEVSEDualChargerOptionsFlow(config_entry)

    def _build_user_schema(self, user_input: dict[str, Any] | None) -> vol.Schema:
        """Build the infrastructure/controller step schema."""
        user_input = {**CONFIG_DEFAULTS, **(user_input or {})}
        return vol.Schema(
            {
                vol.Required(CONF_NAME, default=user_input.get(CONF_NAME, DEFAULT_NAME)): selector.TextSelector(),
                _address_marker(CONF_SMARTEVSE_1_BASE_URL, user_input.get(CONF_SMARTEVSE_1_BASE_URL)): selector.TextSelector(),
                _address_marker(CONF_SMARTEVSE_2_BASE_URL, user_input.get(CONF_SMARTEVSE_2_BASE_URL)): selector.TextSelector(),
                vol.Required(
                    CONF_SETUP_WLED,
                    default=bool(user_input.get(CONF_SETUP_WLED, False)),
                ): selector.BooleanSelector(),
                vol.Required(CONF_MAINS_L1_ENTITY, default=user_input.get(CONF_MAINS_L1_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(CONF_MAINS_L2_ENTITY, default=user_input.get(CONF_MAINS_L2_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(CONF_MAINS_L3_ENTITY, default=user_input.get(CONF_MAINS_L3_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(CONF_EV_METER_L1_ENTITY, default=user_input.get(CONF_EV_METER_L1_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(CONF_EV_METER_L2_ENTITY, default=user_input.get(CONF_EV_METER_L2_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(CONF_EV_METER_L3_ENTITY, default=user_input.get(CONF_EV_METER_L3_ENTITY, "")): _entity_selector("sensor"),
                vol.Required(
                    CONF_EV_METER_IMPORT_ACTIVE_POWER_ENTITY,
                    default=user_input.get(CONF_EV_METER_IMPORT_ACTIVE_POWER_ENTITY, ""),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_EV_METER_IMPORT_ACTIVE_ENERGY_ENTITY,
                    default=_optional_entity_default(user_input, CONF_EV_METER_IMPORT_ACTIVE_ENERGY_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_EV_METER_EXPORT_ACTIVE_ENERGY_ENTITY,
                    default=_optional_entity_default(user_input, CONF_EV_METER_EXPORT_ACTIVE_ENERGY_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_PRICE_SENSOR_ENTITY,
                    default=_optional_entity_default(user_input, CONF_PRICE_SENSOR_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_SCHEDULE_ENTITY,
                    default=_optional_entity_default(user_input, CONF_SCHEDULE_ENTITY),
                ): _entity_selector("schedule"),
            }
        )

    def _build_reconfigure_schema(self, values: dict[str, Any], *, wled_required: bool) -> vol.Schema:
        """Build the reconfigure step schema: the three device addresses only."""
        return vol.Schema(
            {
                _address_marker(CONF_SMARTEVSE_1_BASE_URL, values.get(CONF_SMARTEVSE_1_BASE_URL)): selector.TextSelector(),
                _address_marker(CONF_SMARTEVSE_2_BASE_URL, values.get(CONF_SMARTEVSE_2_BASE_URL)): selector.TextSelector(),
                _address_marker(CONF_WLED_URL, values.get(CONF_WLED_URL), required=wled_required): selector.TextSelector(),
            }
        )

    def _build_vehicle_schema(self, user_input: dict[str, Any] | None) -> vol.Schema:
        """Build the vehicle mapping step schema."""
        user_input = {**CONFIG_DEFAULTS, **(user_input or {})}
        return vol.Schema(
            {
                vol.Optional(CONF_VEHICLE_1_NAME, default=user_input.get(CONF_VEHICLE_1_NAME, DEFAULT_VEHICLE_1_NAME)): selector.TextSelector(),
                vol.Optional(
                    CONF_VEHICLE_1_BATTERY_ENTITY,
                    default=_optional_entity_default(user_input, CONF_VEHICLE_1_BATTERY_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY,
                    default=_optional_entity_default(user_input, CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(CONF_VEHICLE_2_NAME, default=user_input.get(CONF_VEHICLE_2_NAME, DEFAULT_VEHICLE_2_NAME)): selector.TextSelector(),
                vol.Optional(
                    CONF_VEHICLE_2_BATTERY_ENTITY,
                    default=_optional_entity_default(user_input, CONF_VEHICLE_2_BATTERY_ENTITY),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY,
                    default=_optional_entity_default(user_input, CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY),
                ): _entity_selector("sensor"),
            }
        )

    def _build_wled_schema(self, user_input: dict[str, Any] | None) -> vol.Schema:
        """Build the WLED setup step schema."""
        user_input = user_input or {}
        return vol.Schema(
            {
                _address_marker(CONF_WLED_URL, user_input.get(CONF_WLED_URL, CONFIG_DEFAULTS[CONF_WLED_URL])): selector.TextSelector(),
                vol.Required(
                    CONF_WLED_LED_COUNT,
                    default=int(user_input.get(CONF_WLED_LED_COUNT, DEFAULT_WLED_LED_COUNT)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=2000,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_WLED_LED_OFFSET,
                    default=int(user_input.get(CONF_WLED_LED_OFFSET, DEFAULT_WLED_LED_OFFSET)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=2000,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_WLED_PRESETS_JSON,
                    default=user_input.get(CONF_WLED_PRESETS_JSON, build_default_presets_json()),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(
                        multiline=True,
                    )
                ),
            }
        )

    def _normalize_wled_input(self, user_input: dict[str, Any]) -> dict[str, Any]:
        """Validate and normalize WLED step input."""
        return {
            CONF_WLED_URL: _wled_url_or_host(str(user_input[CONF_WLED_URL])),
            CONF_WLED_LED_COUNT: max(1, int(float(user_input[CONF_WLED_LED_COUNT]))),
            CONF_WLED_LED_OFFSET: max(0, int(float(user_input[CONF_WLED_LED_OFFSET]))),
            CONF_WLED_PRESETS_JSON: str(user_input[CONF_WLED_PRESETS_JSON]).strip(),
        }


class SmartEVSEDualChargerOptionsFlow(config_entries.OptionsFlowWithReload):
    """Handle options for SmartEVSE Dual Charger."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        self._config_entry = config_entry
        self._progress_task = None
        self._pending_options: dict[str, Any] | None = None

    def _current_value(self, key: str, fallback: Any) -> Any:
        """Prefer live runtime values when the entry is loaded."""
        if hasattr(self._config_entry, "runtime_data"):
            return self._config_entry.runtime_data.coordinator.data.get(key, fallback)
        return fallback

    def _build_options_schema(self, values: dict[str, Any]) -> vol.Schema:
        """Build the options step schema."""
        return vol.Schema(
            {
                vol.Optional(
                    CONF_VEHICLE_1_NAME,
                    default=values.get(
                        CONF_VEHICLE_1_NAME,
                        self._config_entry.data.get(CONF_VEHICLE_1_NAME, DEFAULT_VEHICLE_1_NAME),
                    ),
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_VEHICLE_2_NAME,
                    default=values.get(
                        CONF_VEHICLE_2_NAME,
                        self._config_entry.data.get(CONF_VEHICLE_2_NAME, DEFAULT_VEHICLE_2_NAME),
                    ),
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_VEHICLE_1_BATTERY_ENTITY,
                    default=_optional_entity_default(
                        values,
                        CONF_VEHICLE_1_BATTERY_ENTITY,
                    ),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY,
                    default=_optional_entity_default(
                        values,
                        CONF_VEHICLE_1_CONNECTION_STATUS_ENTITY,
                    ),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_VEHICLE_2_BATTERY_ENTITY,
                    default=_optional_entity_default(
                        values,
                        CONF_VEHICLE_2_BATTERY_ENTITY,
                    ),
                ): _entity_selector("sensor"),
                vol.Optional(
                    CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY,
                    default=_optional_entity_default(
                        values,
                        CONF_VEHICLE_2_CONNECTION_STATUS_ENTITY,
                    ),
                ): _entity_selector("sensor"),
                vol.Required(
                    CONF_VEHICLE_1_BATTERY_CAPACITY_KWH,
                    default=_battery_capacity_default(values, CONF_VEHICLE_1_BATTERY_CAPACITY_KWH),
                ): _battery_capacity_selector(),
                vol.Required(
                    CONF_VEHICLE_2_BATTERY_CAPACITY_KWH,
                    default=_battery_capacity_default(values, CONF_VEHICLE_2_BATTERY_CAPACITY_KWH),
                ): _battery_capacity_selector(),
                vol.Required(
                    CONF_CHARGE_POLICY_DEFAULT,
                    default=values.get(
                        CONF_CHARGE_POLICY_DEFAULT,
                        self._current_value(
                            "charge_policy",
                            DEFAULT_CHARGE_POLICY,
                        ),
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=charge_policy_select_options(),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_DUTY_CYCLE_MINUTES,
                    default=values.get(
                        CONF_DUTY_CYCLE_MINUTES,
                        self._current_value(
                            CONF_DUTY_CYCLE_MINUTES,
                            DEFAULT_DUTY_CYCLE_MINUTES,
                        ),
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=720,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Required(
                    CONF_UPDATE_INTERVAL,
                    default=values.get(
                        CONF_UPDATE_INTERVAL,
                        self._current_value(
                            CONF_UPDATE_INTERVAL,
                            DEFAULT_UPDATE_INTERVAL,
                        ),
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=60,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Required(
                    CONF_PUSH_CURRENTS,
                    default=values.get(CONF_PUSH_CURRENTS, DEFAULT_PUSH_CURRENTS),
                ): selector.BooleanSelector(),
                vol.Required(
                    CONF_CURRENTS_PUSH_INTERVAL,
                    default=values.get(
                        CONF_CURRENTS_PUSH_INTERVAL,
                        self._current_value(
                            CONF_CURRENTS_PUSH_INTERVAL,
                            DEFAULT_CURRENTS_PUSH_INTERVAL,
                        ),
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=300,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Required(
                    CONF_PUSH_EV_METER,
                    default=values.get(CONF_PUSH_EV_METER, DEFAULT_PUSH_EV_METER),
                ): selector.BooleanSelector(),
                vol.Required(
                    CONF_EV_METER_PUSH_INTERVAL,
                    default=values.get(
                        CONF_EV_METER_PUSH_INTERVAL,
                        self._current_value(
                            CONF_EV_METER_PUSH_INTERVAL,
                            DEFAULT_EV_METER_PUSH_INTERVAL,
                        ),
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=300,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Required(
                    CONF_PUSH_WLED,
                    default=values.get(CONF_PUSH_WLED, DEFAULT_PUSH_WLED),
                ): selector.BooleanSelector(),
                vol.Required(
                    CONF_RECREATE_WLED_PRESETS,
                    default=bool(values.get(CONF_RECREATE_WLED_PRESETS, False)),
                ): selector.BooleanSelector(),
                vol.Required(
                    CONF_NOTIFY_ON_SCHEDULE_WINDOW,
                    default=values.get(CONF_NOTIFY_ON_SCHEDULE_WINDOW, DEFAULT_NOTIFY_ON_SCHEDULE_WINDOW),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_SCHEDULE_NOTIFICATION_SERVICE,
                    default=values.get(CONF_SCHEDULE_NOTIFICATION_SERVICE, ""),
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_SCHEDULE_NOTIFICATION_TARGETS,
                    default=values.get(CONF_SCHEDULE_NOTIFICATION_TARGETS, []),
                ): selector.TextSelector(selector.TextSelectorConfig(multiple=True)),
                vol.Required(
                    CONF_SCHEDULE_REMINDER_MINUTES,
                    default=values.get(CONF_SCHEDULE_REMINDER_MINUTES, DEFAULT_SCHEDULE_REMINDER_MINUTES),
                ): selector.NumberSelector(selector.NumberSelectorConfig(
                    min=0, max=1440, step=1, mode=selector.NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )),
            }
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Manage options."""
        if self._progress_task is not None:
            if not self._progress_task.done():
                return self.async_show_progress(
                    step_id="init",
                    progress_action=CONF_RECREATE_WLED_PRESETS,
                    progress_task=self._progress_task,
                )
            return self.async_show_progress_done(next_step_id="finish_wled")

        base_values = {**self._config_entry.data, **self._config_entry.options}
        errors: dict[str, str] = {}

        if user_input is not None:
            options_data = dict(user_input)
            options_data[CONF_SCHEDULE_NOTIFICATION_SERVICE] = str(
                options_data.get(CONF_SCHEDULE_NOTIFICATION_SERVICE) or ""
            ).strip()
            try:
                validate_notification_options(options_data)
            except ValueError as err:
                errors[CONF_SCHEDULE_NOTIFICATION_SERVICE] = str(err)
            options_data[CONF_VEHICLE_1_NAME] = normalize_vehicle_name(
                str(options_data.get(CONF_VEHICLE_1_NAME, "")),
                DEFAULT_VEHICLE_1_NAME,
            )
            options_data[CONF_VEHICLE_2_NAME] = normalize_vehicle_name(
                str(options_data.get(CONF_VEHICLE_2_NAME, "")),
                DEFAULT_VEHICLE_2_NAME,
            )
            for capacity_key in BATTERY_CAPACITY_OPTION_KEYS:
                try:
                    options_data[capacity_key] = _battery_capacity_kwh(
                        options_data.get(capacity_key, DEFAULT_BATTERY_CAPACITY_KWH)
                    )
                except vol.Invalid:
                    errors[capacity_key] = "invalid_battery_capacity"
            recreate_wled_presets = bool(options_data.pop(CONF_RECREATE_WLED_PRESETS, False))
            if recreate_wled_presets and not errors:
                wled_url = self._config_entry.data.get(CONF_WLED_URL)
                if not wled_url:
                    errors["base"] = "wled_url_required"
                else:
                    presets_json = str(self._config_entry.data.get(CONF_WLED_PRESETS_JSON, "")).strip()
                    try:
                        presets_payload = _parse_presets_json(presets_json) if presets_json else None
                    except vol.Invalid:
                        presets_payload = None
                    self._pending_options = options_data
                    self._progress_task = self.hass.async_create_task(
                        async_recreate_wled_assets(
                            self.hass,
                            wled_url,
                            led_count=int(self._config_entry.data.get(CONF_WLED_LED_COUNT, DEFAULT_WLED_LED_COUNT)),
                            led_offset=int(self._config_entry.data.get(CONF_WLED_LED_OFFSET, DEFAULT_WLED_LED_OFFSET)),
                            presets_payload=presets_payload,
                        )
                    )
                    return self.async_show_progress(
                        step_id="init",
                        progress_action=CONF_RECREATE_WLED_PRESETS,
                        progress_task=self._progress_task,
                    )

            if not errors:
                return self.async_create_entry(title="", data=options_data)

            base_values.update(user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=self._build_options_schema(base_values),
            errors=errors,
        )

    async def async_step_finish_wled(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Finish the WLED preset recreation task before saving options."""
        assert user_input is None
        progress_task = self._progress_task
        pending_options = self._pending_options or {**self._config_entry.options}
        self._progress_task = None
        self._pending_options = None

        if progress_task is None:
            return await self.async_step_init()

        try:
            await progress_task
        except WLEDPresetError as err:
            LOGGER.warning("WLED preset recreation failed: %s", err)
            return self.async_show_form(
                step_id="init",
                data_schema=self._build_options_schema(pending_options),
                errors={"base": "wled_preset_setup_failed"},
            )
        except Exception:
            LOGGER.exception("Unexpected error during WLED preset recreation")
            return self.async_show_form(
                step_id="init",
                data_schema=self._build_options_schema(pending_options),
                errors={"base": "wled_preset_setup_failed"},
            )

        return self.async_create_entry(title="", data=pending_options)
