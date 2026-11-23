"""Reconfigure flow: change the charger and WLED addresses of the existing entry in place.

Runs the real config-entry manager, loader and entity platforms against the
integration in this checkout. Every SmartEVSE/WLED HTTP call is replaced by a mock,
so nothing on the network (and no charger) is ever contacted.
"""

import gc
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
import unittest
from unittest.mock import NonCallableMagicMock, patch

from homeassistant import bootstrap, config_entries, data_entry_flow, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import entity_registry as er
import voluptuous as vol

from custom_components.smartevse_dual_charger import config_flow
from custom_components.smartevse_dual_charger.const import DOMAIN
from custom_components.smartevse_dual_charger.controller import SmartEVSEDualChargerController
from custom_components.smartevse_dual_charger.coordinator import SmartEVSEDualChargerCoordinator

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRY_ID = "01JPRODSMARTEVSEDUALCHARGER"

# Production values after the move to the IoT VLAN (non-secret: LAN addresses only).
PRODUCTION_DATA = {
    "name": "SmartEVSE Dual Charger",
    "smartevse_1_base_url": "192.168.20.242",
    "smartevse_2_base_url": "192.168.20.44",
    "wled_url": "http://192.168.20.81",
    "wled_led_count": 105,
    "wled_led_offset": 11,
    "wled_presets_json": "{}",
    "vehicle_1_name": "Volvo XC40",
    "vehicle_2_name": "Volvo EX30",
    "mains_l1_entity": "sensor.mains_l1",
    "mains_l2_entity": "sensor.mains_l2",
    "mains_l3_entity": "sensor.mains_l3",
    "ev_meter_l1_entity": "sensor.ev_l1",
    "ev_meter_l2_entity": "sensor.ev_l2",
    "ev_meter_l3_entity": "sensor.ev_l3",
    "ev_meter_import_active_power_entity": "sensor.ev_power",
    "schedule_entity": "schedule.charge_schedule",
}
PRODUCTION_OPTIONS = {
    "push_currents": True,
    "push_ev_meter": True,
    "push_wled": True,
    "duty_cycle_minutes": 45,
    "update_interval": 10,
}
STORE_SUFFIXES = ("", ".intelligent", ".charging_costs", ".schedule_reminders")


def tearDownModule():
    # CPython 3.14.3 (macOS) segfaults in dictkeys_decref while it tears modules down
    # at interpreter exit after a test Core has loaded this custom integration, even
    # though every test passed. Collect once, then freeze what the test Core leaves
    # behind so exit-time GC never clears it. Tests in other modules are unaffected.
    gc.collect()
    gc.freeze()


def _store_key(suffix: str) -> str:
    return f"{DOMAIN}.{ENTRY_ID}{suffix}"


class AddressValidationTests(unittest.TestCase):
    def test_accepts_ips_names_and_urls(self):
        for value in (
            "192.168.20.242",
            " 192.168.20.44 ",
            "http://192.168.20.81",
            "https://evse.example.lan:8443",
            "smartevse-1.local",
            "smartevse",
            "[fd00::20]",
            "http://[fd00::20]:80",
        ):
            with self.subTest(value=value):
                self.assertEqual(config_flow._url_or_host(value), value.strip())

    def test_rejects_invalid_addresses_with_vol_invalid_only(self):
        for value in (
            "",
            "   ",
            "foo bar",
            "not a host!",
            "192.168.20.300",
            "192.168.20.242:99999",
            "192.168.20.242:0",
            "http://",
            "http://[::1",
            "ftp://192.168.20.81",
            "user:pass@192.168.20.242",
            "192.168.20.242/?x=1",
            "-evse.local",
            "fd00::20",  # bare IPv6 cannot be joined into a URL; use [fd00::20]
            None,
            42,
        ):
            with self.subTest(value=value), self.assertRaises(vol.Invalid):
                config_flow._url_or_host(value)

    def test_wled_address_is_normalized_to_base_url(self):
        self.assertEqual(config_flow._wled_url_or_host("192.168.20.81"), "http://192.168.20.81")
        self.assertEqual(config_flow._wled_url_or_host("http://192.168.20.81/json/state"), "http://192.168.20.81")
        self.assertEqual(config_flow._wled_url_or_host("wled-ring.local/"), "http://wled-ring.local")


class ReconfigureFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config_dir = Path(directory.name)
        os.symlink(REPO_ROOT / "custom_components", self.config_dir / "custom_components")

        # Network mocks: no SmartEVSE or WLED is ever contacted.
        get_json = patch.object(SmartEVSEDualChargerController, "_async_get_json", autospec=True, return_value=None)
        post = patch.object(SmartEVSEDualChargerController, "_async_post", autospec=True, return_value=True)
        self.get_json = get_json.start()
        self.post = post.start()
        # A session nothing can send through: get/post above never reach it.
        session = patch(
            "custom_components.smartevse_dual_charger.controller.async_get_clientsession",
            return_value=NonCallableMagicMock(name="no-network-session"),
        )
        session.start()
        # The endless meter-push loops are HA-tracked tasks; record each start
        # instead of looping so async_block_till_done can finish.
        self.push_loop_starts = []

        async def record_push_loop(coordinator, *, push_callback, interval_seconds, initial_delay):
            self.push_loop_starts.append((id(coordinator), push_callback.__name__))

        push_loop = patch.object(
            SmartEVSEDualChargerCoordinator, "_async_run_push_loop", autospec=True, side_effect=record_push_loop
        )
        push_loop.start()
        self.addCleanup(push_loop.stop)
        self.addCleanup(get_json.stop)
        self.addCleanup(post.stop)
        self.addCleanup(session.stop)

        hass = self.hass = HomeAssistant(str(self.config_dir))
        hass.config.skip_pip = True
        hass.config.time_zone = "Europe/Tallinn"
        hass.state = CoreState.running
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        # The same registry/translation/config-entry bootstrap a real Core start uses.
        self.assertTrue(await bootstrap.async_load_base_functionality(hass))
        await loader.async_get_custom_components(hass)
        self.addAsyncCleanup(self._stop_hass)

        for entity_id, value in (
            ("sensor.mains_l1", "10.0"), ("sensor.mains_l2", "11.0"), ("sensor.mains_l3", "12.0"),
            ("sensor.ev_l1", "6.0"), ("sensor.ev_l2", "6.0"), ("sensor.ev_l3", "6.0"),
            ("sensor.ev_power", "4100"),
        ):
            hass.states.async_set(entity_id, value, {"unit_of_measurement": "A"})

        self.entry = config_entries.ConfigEntry(
            data=dict(PRODUCTION_DATA),
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            entry_id=ENTRY_ID,
            minor_version=1,
            options=dict(PRODUCTION_OPTIONS),
            source=config_entries.SOURCE_USER,
            subentries_data=None,
            title="SmartEVSE Dual Charger",
            unique_id=DOMAIN,
            version=1,
        )
        await hass.config_entries.async_add(self.entry)
        await hass.async_block_till_done()
        self.assertIs(self.entry.state, ConfigEntryState.LOADED)

    async def _stop_hass(self):
        await self.hass.async_stop(force=True)

    async def _start_reconfigure(self):
        return await self.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": self.entry.entry_id},
        )

    def _registry_snapshot(self):
        registry = er.async_get(self.hass)
        return sorted(
            (item.entity_id, item.unique_id, item.platform)
            for item in er.async_entries_for_config_entry(registry, self.entry.entry_id)
        )

    def _defaults(self, result):
        return {
            str(key): key.default() for key in result["data_schema"].schema
            if key.default is not vol.UNDEFINED
        }

    def _posted_urls(self):
        return [call.args[1] for call in self.post.call_args_list]

    async def test_form_is_prefilled_with_current_addresses_only(self):
        result = await self._start_reconfigure()
        self.assertEqual(result["type"], data_entry_flow.FlowResultType.FORM)
        self.assertEqual(result["step_id"], "reconfigure")
        self.assertEqual(
            self._defaults(result),
            {
                "smartevse_1_base_url": "192.168.20.242",
                "smartevse_2_base_url": "192.168.20.44",
                "wled_url": "http://192.168.20.81",
            },
        )
        self.assertEqual(result["description_placeholders"], {"wled_led_count": "105", "wled_led_offset": "11"})

    async def test_save_updates_addresses_in_place_and_reloads(self):
        runtime_before = self.entry.runtime_data
        entities_before = self._registry_snapshot()
        self.assertTrue(entities_before)
        # Persisted controller state that must survive the reload.
        await runtime_before.controller._store.async_save({"reconfigure_sentinel": "kept"})
        store_keys_before = {
            "controller": runtime_before.controller._store.key,
            "charging_costs": runtime_before.controller._cost_store.key,
            "schedule_reminders": runtime_before.controller._schedule_reminders._store.key,
            "intelligent": runtime_before.controller._intelligent._store.key,
        }
        self.assertEqual(
            sorted(store_keys_before.values()),
            sorted(_store_key(suffix) for suffix in STORE_SUFFIXES),
        )

        result = await self._start_reconfigure()
        result = await self.hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "smartevse_1_base_url": " 192.168.30.242 ",
                "smartevse_2_base_url": "smartevse-2.iot.lan",
                "wled_url": "192.168.30.81/json/state",
            },
        )
        await self.hass.async_block_till_done()

        self.assertEqual(result["type"], data_entry_flow.FlowResultType.ABORT)
        self.assertEqual(result["reason"], "reconfigure_successful")

        # Same single entry, same IDs, only the three addresses changed.
        entries = self.hass.config_entries.async_entries(DOMAIN)
        self.assertEqual([entry.entry_id for entry in entries], [ENTRY_ID])
        self.assertIs(entries[0], self.entry)
        self.assertEqual(self.entry.unique_id, DOMAIN)
        self.assertEqual(
            dict(self.entry.data),
            {
                **PRODUCTION_DATA,
                "smartevse_1_base_url": "192.168.30.242",
                "smartevse_2_base_url": "smartevse-2.iot.lan",
                "wled_url": "http://192.168.30.81",
            },
        )
        self.assertEqual(dict(self.entry.options), PRODUCTION_OPTIONS)

        # Reloaded: a new runtime, loaded, on the same stores and entities.
        self.assertIs(self.entry.state, ConfigEntryState.LOADED)
        runtime_after = self.entry.runtime_data
        self.assertIsNot(runtime_after, runtime_before)
        controller = runtime_after.controller
        self.assertEqual(
            {
                "controller": controller._store.key,
                "charging_costs": controller._cost_store.key,
                "schedule_reminders": controller._schedule_reminders._store.key,
                "intelligent": controller._intelligent._store.key,
            },
            store_keys_before,
        )
        self.assertEqual(controller._mutable.get("reconfigure_sentinel"), "kept")
        self.assertEqual(self._registry_snapshot(), entities_before)
        storage_files = {path.name for path in (self.config_dir / ".storage").glob(f"{DOMAIN}.*")}
        self.assertTrue(all(name.startswith(f"{DOMAIN}.{ENTRY_ID}") for name in storage_files), storage_files)

        # The new coordinator restarted both meter-push loops ...
        new_coordinator = id(runtime_after.coordinator)
        self.assertCountEqual(
            [name for owner, name in self.push_loop_starts if owner == new_coordinator],
            ["_async_push_currents", "_async_push_ev_meter"],
        )
        # ... and the reloaded controller polls and pushes meters to the new addresses only.
        self.post.reset_mock()
        await controller.async_push_currents()
        await controller.async_push_ev_meter()
        self.assertCountEqual(
            self._posted_urls(),
            [
                "http://192.168.30.242/currents",
                "http://smartevse-2.iot.lan/currents",
                "http://192.168.30.242/ev_meter",
                "http://smartevse-2.iot.lan/ev_meter",
            ],
        )
        self.assertIsNotNone(controller._mutable.get("last_meter_push"))
        self.assertIsNotNone(controller._mutable.get("last_ev_meter_push"))
        self.assertEqual(controller._configured_base_urls(), ["192.168.30.242", "smartevse-2.iot.lan"])
        self.assertEqual(controller._entry_data["wled_url"], "http://192.168.30.81")
        polled = {call.args[1] for call in self.get_json.call_args_list}
        self.assertIn("http://192.168.30.242/settings", polled)
        self.assertIn("http://smartevse-2.iot.lan/settings", polled)

    async def test_saving_unchanged_addresses_still_reloads_cleanly(self):
        runtime_before = self.entry.runtime_data
        result = await self._start_reconfigure()
        result = await self.hass.config_entries.flow.async_configure(result["flow_id"], self._defaults(result))
        await self.hass.async_block_till_done()
        self.assertEqual(result["reason"], "reconfigure_successful")
        self.assertEqual(dict(self.entry.data), PRODUCTION_DATA)
        self.assertIs(self.entry.state, ConfigEntryState.LOADED)
        self.assertIsNot(self.entry.runtime_data, runtime_before)

    async def test_invalid_addresses_are_rejected_and_entry_is_unchanged(self):
        runtime_before = self.entry.runtime_data
        result = await self._start_reconfigure()
        result = await self.hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "smartevse_1_base_url": "192.168.20.300",
                "smartevse_2_base_url": "http://[::1",
                "wled_url": "",
            },
        )
        await self.hass.async_block_till_done()

        self.assertEqual(result["type"], data_entry_flow.FlowResultType.FORM)
        self.assertEqual(result["step_id"], "reconfigure")
        self.assertEqual(
            result["errors"],
            {
                "smartevse_1_base_url": "invalid_address",
                "smartevse_2_base_url": "invalid_address",
                "wled_url": "invalid_address",
            },
        )
        # The typed values are shown again for correction.
        self.assertEqual(self._defaults(result)["smartevse_1_base_url"], "192.168.20.300")
        self.assertEqual(dict(self.entry.data), PRODUCTION_DATA)
        self.assertIs(self.entry.state, ConfigEntryState.LOADED)
        self.assertIs(self.entry.runtime_data, runtime_before)

        # A corrected submit in the same flow succeeds.
        result = await self.hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "smartevse_1_base_url": "192.168.20.242",
                "smartevse_2_base_url": "192.168.20.45",
                "wled_url": "http://192.168.20.81",
            },
        )
        await self.hass.async_block_till_done()
        self.assertEqual(result["reason"], "reconfigure_successful")
        self.assertEqual(self.entry.data["smartevse_2_base_url"], "192.168.20.45")

    async def test_wled_may_stay_blank_only_when_never_configured(self):
        self.hass.config_entries.async_update_entry(
            self.entry,
            data={key: value for key, value in PRODUCTION_DATA.items() if not key.startswith("wled_")},
        )
        await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.hass.async_block_till_done()

        result = await self._start_reconfigure()
        self.assertEqual(self._defaults(result)["wled_url"], "")
        result = await self.hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"smartevse_1_base_url": "192.168.20.242", "smartevse_2_base_url": "192.168.20.44", "wled_url": ""},
        )
        await self.hass.async_block_till_done()
        self.assertEqual(result["reason"], "reconfigure_successful")
        self.assertNotIn("wled_url", self.entry.data)
        self.assertIs(self.entry.state, ConfigEntryState.LOADED)

    async def test_user_step_still_refuses_a_second_entry(self):
        result = await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        self.assertEqual(result["type"], data_entry_flow.FlowResultType.ABORT)
        self.assertIn(result["reason"], ("already_configured", "single_instance_allowed"))
        self.assertEqual(len(self.hass.config_entries.async_entries(DOMAIN)), 1)


class TranslationTests(unittest.TestCase):
    def test_reconfigure_strings_exist(self):
        strings = json.loads(
            (REPO_ROOT / "custom_components" / DOMAIN / "translations" / "en.json").read_text(encoding="utf-8")
        )
        step = strings["config"]["step"]["reconfigure"]
        self.assertEqual(set(step["data"]), set(config_flow.ADDRESS_KEYS))
        self.assertIn("{wled_led_count}", step["description"])
        self.assertIn("invalid_address", strings["config"]["error"])


if __name__ == "__main__":
    unittest.main()
