"""Native HA safety reconciliation regressions using virtual outputs only.

Run with the native HA environment used by validate.yml. No production config,
credentials, HTTP endpoints, MQTT clients, shell service or real devices.
"""
import asyncio
from contextlib import contextmanager
from datetime import timedelta
import logging
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from homeassistant.util.dt import parse_duration
from network_fixture import sandbox_network
import runtime_fixture

PREFIX = "irrigation_"
ZONE1 = "switch.kloggy_fixture_zone1"
ZONE2 = "switch.kloggy_fixture_zone2"
MASTER = "input_boolean.irrigation_master_control_switch"
MODE = "input_boolean.irrigation_disable_switches"
LATCH = "input_boolean.irrigation_stop_in_progress"
CANCEL = "script.irrigation_cancel_irrigation"
WORKER = "script.irrigation_run_a_cycle"
STARTER = "automation.irrigation_triggered_cycle_start"
SERVICE = "timer.irrigation_service_mode"
ZONE_TIMER = "timer.irrigation_zone1_timer"
ORPHAN = "orphan_output_detected"
CAP = "zone_duration_exceeds_safety_limit"
EARLY_OFF = "output_early_off"


@contextmanager
def observe_boot(events, initial_mapping):
    """Provide restored mapping and capture events before native HA's start event."""
    original = runtime_fixture.async_setup_component

    async def setup(hass, domain, config):
        if domain == "input_text" and initial_mapping:
            entity = config["input_text"]["irrigation_zone1_switch_entity_id"]
            entity["initial"] = ZONE1
        if domain == "homeassistant":
            hass.bus.async_listen(
                "irrigation_decision", lambda event: events.append(dict(event.data))
            )
        return await original(hass, domain, config)

    with patch.object(runtime_fixture, "async_setup_component", setup):
        yield


class SafetyReconciliation(unittest.IsolatedAsyncioTestCase):
    async def boot(self, *, mapped=False, output=None, faults=None):
        self.events = []
        self.tmp = tempfile.TemporaryDirectory(prefix="irrigation-safety-reconciliation-")
        self.addCleanup(self.tmp.cleanup)
        with observe_boot(self.events, mapped):
            self.hass, self.calls = await runtime_fixture.create_hass(
                Path(self.tmp.name), faults=faults,
                output_states={ZONE1: output} if output is not None else None,
            )
        self.addAsyncCleanup(self.shutdown)
        await self.until(lambda: (
            self.state("input_boolean.irrigation_output_mode_initialized") == "on"
            and self.state(CANCEL) == "off" and self.state(LATCH) == "off"
        ))

    async def shutdown(self):
        # Cleanup never dispatches simulated valve service calls.
        await self.set_boolean("disable_switches", True)
        await self.hass.async_stop()

    def state(self, entity):
        state = self.hass.states.get(entity)
        return state.state if state else None

    def attribute(self, entity, attribute):
        state = self.hass.states.get(entity)
        return state.attributes.get(attribute) if state else None

    def report(self, reason):
        return [event for event in self.events if event.get("reason") == reason]

    async def call(self, domain, action, **data):
        await self.hass.services.async_call(domain, action, data, blocking=True)

    async def set_boolean(self, key, enabled):
        await self.call("input_boolean", "turn_on" if enabled else "turn_off",
                        entity_id=f"input_boolean.{PREFIX}{key}")

    async def set_text(self, key, value):
        await self.call("input_text", "set_value", entity_id=f"input_text.{PREFIX}{key}",
                        value=value)

    async def set_number(self, key, value):
        await self.call("input_number", "set_value", entity_id=f"input_number.{PREFIX}{key}",
                        value=value)

    async def until(self, condition, timeout=12):
        try:
            async with asyncio.timeout(timeout):
                while not condition():
                    await asyncio.sleep(.025)
        except TimeoutError:
            self.fail(f"Timed out: calls={self.calls[-12:]!r}, events={self.events[-12:]!r}")

    async def configure_cycle(self, *, testing, limit=0):
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_text("zone2_switch_entity_id", ZONE2)
        await self.set_number("number_of_zones", 2)
        await self.set_number("cycle3_zone1_duration", 2 if not testing else 30)
        await self.set_number("cycle3_zone2_duration", 1 if not testing else 30)
        await self.set_number("max_effective_zone_minutes", limit)
        await self.set_boolean("testing_mode", testing)
        await self.set_boolean("disable_switches", False)
        await self.set_boolean("master_control_switch", True)
        await self.until(lambda: self.state(STARTER) == "on")
        await self.until(lambda: self.state(
            "sensor.irrigation_cycle3_zone1_actual_duration_in_seconds"
        ) in ("30", "120"))

    async def test_boot_and_reconnect_only_diagnose_orphan_in_simulation(self):
        await self.boot(mapped=True, output="on")
        self.assertEqual(self.state(MODE), "on")
        await self.until(lambda: len(self.report(ORPHAN)) == 1)
        self.assertEqual(self.state(ZONE1), "on")
        self.assertEqual(self.calls, [])

        # Unknown/unavailable isn't confirmation that the switch is already OFF.
        self.hass.states.async_set(ZONE1, "unavailable")
        await asyncio.sleep(.3)
        self.assertEqual(len(self.report(ORPHAN)), 1)
        self.hass.states.async_set(ZONE1, "on")
        await self.until(lambda: len(self.report(ORPHAN)) == 2)
        # Repeated reports with only attributes changed must not spam decisions.
        self.hass.states.async_set(ZONE1, "on", {"rssi": -50})
        await asyncio.sleep(1.3)  # longer than the observer settle interval
        self.assertEqual(len(self.report(ORPHAN)), 2)
        self.assertEqual(self.calls, [])

    async def test_service_mode_expires_and_orphan_is_visible_without_closing_it(self):
        await self.boot(mapped=True, output="off")
        await self.call("script", "irrigation_begin_service_mode")
        await self.until(lambda: self.state(SERVICE) == "active")
        duration = self.attribute(SERVICE, "duration")
        self.assertEqual(parse_duration(str(duration)), timedelta(minutes=40))
        expiration = self.attribute(SERVICE, "finishes_at")
        self.assertIsNotNone(expiration)
        await asyncio.sleep(.2)
        await self.call("script", "irrigation_begin_service_mode")
        self.assertEqual(self.attribute(SERVICE, "finishes_at"), expiration)
        self.hass.states.async_set(ZONE1, "on")
        await asyncio.sleep(1.3)  # longer than the observer settle interval
        self.assertFalse(self.report(ORPHAN))
        self.assertEqual(self.calls, [])
        # Exercise HA timer.finished / expiry, not a manually set idle state.
        # The production 40-minute configuration was asserted above.
        await self.call("timer", "start", entity_id=SERVICE, duration="00:00:01")
        await self.until(lambda: self.state(SERVICE) == "idle")
        await self.until(lambda: len(self.report(ORPHAN)) == 1)
        self.assertEqual(self.state(ZONE1), "on")
        self.assertEqual(self.calls, [])

    async def test_cancel_lock_remains_on_until_inactive_dwell_and_recovery(self):
        await self.boot()
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_boolean("disable_switches", False)
        self.hass.states.async_set(ZONE1, "on")
        original = self.hass.services.async_services()["automation"]["turn_off"]
        fault = asyncio.Event()
        async def fail_once(call):
            if self.state(LATCH) == "on" and not fault.is_set():
                fault.set()
                raise RuntimeError("Injected CANCEL failure after latch acquisition")
            await original.job.target(call)

        self.hass.services.async_register(
            "automation", "turn_off", fail_once,
            schema=original.schema, supports_response=original.supports_response,
        )
        try:
            await self.call("script", "turn_on", entity_id=CANCEL)
            await self.until(fault.is_set)
            await self.until(lambda: self.state(CANCEL) == "off")
            began = time.monotonic()
            self.assertEqual(self.state(LATCH), "on")
            self.assertEqual(self.state(ZONE1), "on")
            await asyncio.sleep(2)
            self.assertEqual(self.state(LATCH), "on")
            self.assertTrue(all(action != "turn_off" for action, _ in self.calls))
            await self.until(lambda: self.state(ZONE1) == "off", timeout=26)
            self.assertGreaterEqual(time.monotonic() - began, 14)
            await self.until(lambda: self.state(CANCEL) == self.state(LATCH) == "off")
            self.assertIn(["turn_off", ZONE1], self.calls)
            self.assertFalse(any(action == "turn_on" for action, _ in self.calls))
        finally:
            self.hass.services.async_register(
                "automation", "turn_off", original.job.target,
                schema=original.schema, supports_response=original.supports_response,
            )

    async def test_zone_above_optional_cap_is_rejected_without_timer_or_open(self):
        await self.boot()
        await self.configure_cycle(testing=False, limit=1)
        # Exclude zone 2 so this checks rejection rather than later-zone policy.
        await self.set_number("cycle3_zone2_duration", 0)
        starts = []
        self.hass.bus.async_listen("timer.started", lambda event: starts.append(event.data))
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.report(CAP))
        await self.until(lambda: (
            self.state(WORKER) == self.state(CANCEL) == self.state(LATCH) == "off"
            and self.state("input_boolean.irrigation_cycle3_running") == "off"
        ))
        self.assertEqual(self.state(ZONE_TIMER), "idle")
        self.assertNotIn(ZONE_TIMER, [event.get("entity_id") for event in starts])
        rejected = self.report(CAP)[0]
        self.assertEqual((int(rejected["seconds"]), int(rejected["maximum"])), (120, 60))
        self.assertNotIn(["turn_on", ZONE1], self.calls)
        # Negative control: zero means bypass this safety cap and keep the
        # original 120-second duration, not silently clamp it.
        await self.set_number("max_effective_zone_minutes", 0)
        await self.set_boolean("master_control_switch", True)
        await self.until(lambda: self.state(STARTER) == "on")
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.state(ZONE_TIMER) == "active"
                         and self.state(ZONE1) == "on")
        self.assertEqual(parse_duration(str(self.attribute(ZONE_TIMER, "duration"))),
                         timedelta(seconds=120))

    async def test_early_output_off_aborts_before_later_zone(self):
        await self.boot()
        await self.configure_cycle(testing=True)
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.state(ZONE_TIMER) == "active"
                         and self.state(ZONE1) == "on")
        self.assertIn(["turn_on", ZONE1], self.calls)
        self.assertFalse(self.report(EARLY_OFF))
        self.hass.states.async_set(ZONE1, "off")  # mimic early hardware cut-off
        await self.until(lambda: self.report(EARLY_OFF))
        event = self.report(EARLY_OFF)[0]
        self.assertEqual((event.get("output"), event.get("output_state")), (ZONE1, "off"))
        await self.until(lambda: self.state(MASTER) == self.state(WORKER)
                         == self.state(CANCEL) == self.state(LATCH) == "off"
                         and self.state(ZONE_TIMER) == "idle")
        self.assertNotIn(["turn_on", ZONE2], self.calls)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    with sandbox_network():
        unittest.main(verbosity=2)
