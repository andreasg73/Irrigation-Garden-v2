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
WATCHDOG = "automation.irrigation_output_watchdog"
DEADLINE = "input_datetime.irrigation_failsafe_deadline"
LEDGER = "sensor.irrigation_stop_ledger"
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
        await self.start_ha(mapped=mapped, faults=faults,
                            outputs={ZONE1: output} if output is not None else None)
        self.addAsyncCleanup(self.shutdown)
        await self.until(lambda: (
            self.state("input_boolean.irrigation_output_mode_initialized") == "on"
            and self.state(CANCEL) == "off" and self.state(LATCH) == "off"
        ))

    async def start_ha(self, *, mapped=False, outputs=None, faults=None):
        with observe_boot(self.events, mapped):
            self.hass, self.calls = await runtime_fixture.create_hass(
                Path(self.tmp.name), faults=faults, output_states=outputs,
            )

    async def shutdown(self):
        # Cleanup never dispatches simulated valve service calls.
        if self.hass.is_running:
            await self.set_boolean("disable_switches", True)
            await self.hass.async_stop()

    def pending(self):
        return set(self.attribute(LEDGER, "outputs") or [])

    async def stop_with_pending(self, expected):
        await self.call("script", "irrigation_cancel_irrigation")
        await self.until(lambda: self.state(CANCEL) == "off")
        self.assertEqual(self.state(LATCH), "on")
        self.assertTrue(set(expected) <= self.pending(), self.pending())

    async def until_reconciled(self):
        await self.until(lambda: self.state(CANCEL) == self.state(LATCH) == "off"
                         and not self.pending(), timeout=29)

    @contextmanager
    def before_off(self, callback):
        original = self.hass.services.async_services()["switch"]["turn_off"]

        async def wrapped(call):
            ids = call.data.get("entity_id", [])
            await callback([ids] if isinstance(ids, str) else ids)
            await original.job.target(call)

        self.hass.services.async_register(
            "switch", "turn_off", wrapped,
            schema=original.schema, supports_response=original.supports_response,
        )
        try:
            yield
        finally:
            self.hass.services.async_register(
                "switch", "turn_off", original.job.target,
                schema=original.schema, supports_response=original.supports_response,
            )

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


    async def test_cancel_remembers_mapped_nonactive_entity_removed_from_ha(self):
        await self.boot()
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_text("zone2_switch_entity_id", ZONE2)
        await self.set_boolean("disable_switches", False)
        self.hass.states.async_set(ZONE2, "on")
        self.assertTrue(self.hass.states.async_remove(ZONE2))
        self.assertIsNone(self.state(ZONE2))
        self.assertNotEqual(self.state("input_text.irrigation_active_switch"), ZONE2)

        await self.stop_with_pending({ZONE2})
        self.assertNotIn(["turn_off", ZONE2], self.calls)
        self.hass.states.async_set(ZONE2, "on")
        await self.until_reconciled()
        self.assertEqual(self.state(ZONE2), "off")
        self.assertIn(["turn_off", ZONE2], self.calls)
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls))

    async def test_remapping_does_not_forget_unacknowledged_output(self):
        faults = {("turn_off", ZONE1): "ignore"}
        await self.boot(faults=faults)
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_boolean("disable_switches", False)
        self.hass.states.async_set(ZONE1, "on")
        await self.stop_with_pending({ZONE1})
        self.assertIn(["turn_off", ZONE1], self.calls)

        await self.set_text("zone1_switch_entity_id", ZONE2)
        self.assertIn(ZONE1, self.pending())
        self.assertEqual(self.state(LATCH), "on")
        first = len(self.calls)
        faults.clear()
        await self.until_reconciled()
        self.assertEqual(self.state(ZONE1), "off")
        self.assertIn(["turn_off", ZONE1], self.calls[first:])
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls))

    async def test_native_restart_recovers_multiple_pending_outputs(self):
        await self.boot()
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_text("zone2_switch_entity_id", ZONE2)
        await self.set_boolean("disable_switches", False)
        for valve in (ZONE1, ZONE2):
            self.hass.states.async_set(valve, "unavailable")
        await self.stop_with_pending({ZONE1, ZONE2})

        # Remove both live mappings so a fresh enumeration alone cannot find
        # the previous targets. Let native shutdown persist the RestoreEntity.
        await self.set_text("zone1_switch_entity_id", "Not set")
        await self.set_text("zone2_switch_entity_id", "Not set")
        await self.hass.async_stop()
        await self.start_ha(outputs={ZONE1: "on", ZONE2: "unavailable"})
        self.assertEqual(self.state("input_text.irrigation_zone1_switch_entity_id"), "Not set")
        self.assertEqual(self.state("input_text.irrigation_zone2_switch_entity_id"), "Not set")
        self.assertEqual(self.state(MODE), "off")
        self.assertEqual(self.state(LATCH), "on")
        self.assertTrue({ZONE1, ZONE2} <= self.pending(), self.pending())
        self.assertNotIn(["turn_off", ZONE2], self.calls)

        # One good confirmation isn't enough to release the persisted STOP.
        await self.until(lambda: self.state(ZONE1) == "off", timeout=29)
        self.assertEqual(self.state(LATCH), "on")
        self.assertIn(ZONE2, self.pending())
        self.hass.states.async_set(ZONE2, "on")
        await self.until_reconciled()
        self.assertEqual(self.state(ZONE2), "off")
        self.assertIn(["turn_off", ZONE2], self.calls)
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls))

    async def test_watchdog_closes_returning_output_while_other_remains_unavailable(self):
        await self.boot()
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_boolean("disable_switches", False)
        for valve in (ZONE1, ZONE2):
            self.hass.states.async_set(valve, "unavailable")
        await self.stop_with_pending({ZONE1})
        self.assertEqual(self.pending(), {ZONE1})
        first = len(self.calls)
        lock_transitions = []

        def observe_lock(event):
            if event.data["entity_id"] == LATCH:
                new = event.data.get("new_state")
                lock_transitions.append(new.state if new else None)

        # The assertion covers any brief OFF, not just the final lock state.
        self.hass.bus.async_listen("state_changed", observe_lock)
        # ZONE2 is newly mapped during a STOP whose ledger contains only
        # unavailable ZONE1. Old recovery that inspected only the ledger
        # could never see ZONE2 return ON.
        await self.set_text("zone2_switch_entity_id", ZONE2)
        self.assertEqual(self.pending(), {ZONE1})
        self.assertEqual(self.state(ZONE2), "unavailable")
        self.hass.states.async_set(ZONE2, "on")
        # No manual CANCEL, additional mapping changes, or feedback from ZONE1.
        await self.until(lambda: self.state(ZONE2) == "off"
                         and self.state(CANCEL) == "off", timeout=29)
        await self.hass.async_block_till_done()
        self.assertIn(["turn_off", ZONE2], self.calls[first:])
        self.assertNotIn(["turn_off", ZONE1], self.calls[first:])
        self.assertEqual(self.state(ZONE1), "unavailable")
        self.assertEqual(self.state(LATCH), "on")
        self.assertIn(ZONE1, self.pending())
        self.assertNotIn("off", lock_transitions)
        self.assertNotIn(None, lock_transitions)
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls))

    async def test_concurrent_deadline_master_off_and_stop_stop_worker_first(self):
        await self.boot()
        await self.configure_cycle(testing=True)
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.state(ZONE1) == "on"
                         and self.state(ZONE_TIMER) == "active")
        first = len(self.calls)
        boundaries = []
        feedback_during_cancel = []
        entered = asyncio.Event()
        release = asyncio.Event()

        def observe_feedback(event):
            if event.data["entity_id"] == ZONE2:
                old = event.data.get("old_state")
                new = event.data.get("new_state")
                feedback_during_cancel.append((
                    old.state if old else None, new.state if new else None,
                    self.state(CANCEL), self.state(LATCH),
                ))

        async def observe(ids):
            # Published state changes can lag real worker cancellation.
            worker = self.hass.data["script"].get_entity(WORKER)
            cancel = self.hass.data["script"].get_entity(CANCEL)
            boundaries.extend((entity, worker.is_on, cancel.is_on) for entity in ids)
            if ZONE1 in ids and not entered.is_set():
                entered.set()
                await release.wait()

        self.hass.bus.async_listen("state_changed", observe_feedback)
        with self.before_off(observe):
            signals = asyncio.gather(
                self.call("input_datetime", "set_datetime", entity_id=DEADLINE,
                          timestamp=time.time() - 3),
                self.set_boolean("master_control_switch", False),
                self.call("script", "turn_on", entity_id=CANCEL),
            )
            try:
                # The first physical OFF is blocked inside CANCEL. Inject and
                # observe both distinct transitions before releasing that call.
                await self.until(entered.is_set)
                self.assertEqual(self.state(CANCEL), "on")
                self.assertEqual(self.state(LATCH), "on")
                self.assertEqual(self.state(ZONE2), "off")
                self.hass.states.async_set(ZONE2, "unavailable")
                await self.until(lambda: ("off", "unavailable", "on", "on")
                                 in feedback_during_cancel)
                self.hass.states.async_set(ZONE2, "on")
                await self.until(lambda: ("unavailable", "on", "on", "on")
                                 in feedback_during_cancel)
                self.assertNotIn(["turn_off", ZONE2], self.calls[first:])
            finally:
                release.set()
                await asyncio.wait_for(signals, timeout=24)
            await self.until(lambda: self.state(MASTER) == self.state(WORKER)
                             == self.state(CANCEL) == self.state(LATCH) == "off"
                             and self.state(ZONE_TIMER) == "idle"
                             and self.state(ZONE1) == self.state(ZONE2) == "off"
                             and not self.pending())

        self.assertTrue(boundaries)
        self.assertTrue(all(not worker and cancel for _, worker, cancel in boundaries),
                        boundaries)
        self.assertIn(["turn_off", ZONE2], self.calls[first:])
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls[first:]))
        self.assertNotIn(["turn_on", ZONE2], self.calls)

    async def start_ownership_diagnostic_worker(self):
        await self.boot()
        await self.configure_cycle(testing=True)
        # Master ON arms the watchdog. Disable only that automation to verify
        # the read-only observer independently while the virtual worker runs.
        await self.call("automation", "turn_off", entity_id=WATCHDOG, stop_actions=True)
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.state(ZONE1) == "on"
                         and self.state(ZONE_TIMER) == "active")
        self.assertEqual(self.state(WATCHDOG), "off")

    async def test_orphan_diagnostic_reclassifies_live_owner_when_deadline_expires(self):
        await self.start_ownership_diagnostic_worker()
        first = len(self.calls)
        deadline = int(time.time()) + 4
        await self.call("input_datetime", "set_datetime", entity_id=DEADLINE,
                        timestamp=deadline)
        self.assertEqual(self.state(WATCHDOG), "off")
        self.assertFalse(self.report(ORPHAN))
        self.assertEqual(self.attribute("sensor.irrigation_output_monitor", "orphaned"), [])

        # No state is injected after setting a valid future deadline.
        await self.until(lambda: any(ZONE1 in row.get("outputs", [])
                                     for row in self.report(ORPHAN)), timeout=9)
        self.assertGreaterEqual(time.time(), deadline - .1)
        self.assertEqual(self.state(WORKER), "on")
        self.assertEqual(self.state(ZONE1), "on")
        self.assertEqual(self.calls[first:], [])

    async def test_unavailable_deadline_cannot_retain_ownership_with_stale_timestamp(self):
        await self.start_ownership_diagnostic_worker()
        await self.until(lambda: self.attribute("sensor.irrigation_output_monitor",
                                                "orphaned") == [])
        old = self.hass.states.get(DEADLINE)
        self.assertIsNotNone(old)
        self.assertGreater(float(old.attributes["timestamp"]), time.time() + 10)
        self.assertFalse(self.report(ORPHAN))
        self.assertEqual(self.state(WORKER), "on")
        self.assertEqual(self.state(MASTER), "on")
        first = len(self.calls)

        self.hass.states.async_set(DEADLINE, "unavailable", dict(old.attributes))
        self.assertEqual(self.attribute(DEADLINE, "timestamp"), old.attributes["timestamp"])
        await self.until(lambda: any(ZONE1 in row.get("outputs", [])
                                     for row in self.report(ORPHAN)))
        self.assertLess(time.time(), float(old.attributes["timestamp"]))
        self.assertEqual(self.state(WORKER), "on")
        self.assertEqual(self.state(ZONE1), "on")
        self.assertEqual(self.calls[first:], [])

    async def test_watchdog_queue_saturation_is_observed_during_real_cancel(self):
        await self.boot()
        await self.configure_cycle(testing=True)
        await self.set_boolean("cycle3_running", True)
        await self.until(lambda: self.state(ZONE1) == "on"
                         and self.state(ZONE_TIMER) == "active")
        entered = asyncio.Event()
        release = asyncio.Event()
        wake = None

        async def gate(ids):
            if ZONE1 in ids and not entered.is_set():
                entered.set()
                await release.wait()

        with self.before_off(gate):
            try:
                # Deadline expiry starts the watchdog-owned CANCEL and blocks
                # at the fixture output boundary while the queue is inspected.
                await self.call("input_datetime", "set_datetime", entity_id=DEADLINE,
                                timestamp=time.time() - 3)
                await self.until(entered.is_set)
                wake = asyncio.create_task(self.call("automation", "trigger",
                                                     entity_id=WATCHDOG))
                await self.until(lambda: self.attribute(WATCHDOG, "current") == 2)
                self.assertEqual(self.state(LATCH), "on")
                self.assertEqual(self.state(ZONE1), "on")
                # A third request returns while the only executor is still
                # blocked and the second slot occupied. It did not enqueue.
                await asyncio.wait_for(self.call("automation", "trigger", entity_id=WATCHDOG),
                                       timeout=2)
                self.assertEqual(self.attribute(WATCHDOG, "current"), 2)
                self.assertFalse(release.is_set())
            finally:
                release.set()
                if wake is not None:
                    await asyncio.wait_for(wake, timeout=24)
            await self.until(lambda: self.attribute(WATCHDOG, "current") == 0
                             and self.state(CANCEL) == self.state(LATCH) == "off"
                             and not self.pending())
        self.assertEqual(self.state(ZONE1), "off")
        self.assertNotIn(["turn_on", ZONE2], self.calls)

    async def test_simulation_does_not_discard_pending_physical_stop(self):
        faults = {("turn_off", ZONE1): "ignore"}
        await self.boot(faults=faults)
        await self.set_text("zone1_switch_entity_id", ZONE1)
        await self.set_boolean("disable_switches", False)
        self.hass.states.async_set(ZONE1, "on")
        await self.stop_with_pending({ZONE1})

        await self.set_boolean("disable_switches", True)
        first = len(self.calls)
        faults.clear()
        # Explicit CANCEL while simulated cannot bypass physical pending debt.
        await self.stop_with_pending({ZONE1})
        self.assertEqual(self.calls[first:], [])
        self.assertEqual(self.state(ZONE1), "on")
        self.assertEqual(self.state(MODE), "on")

        await self.set_boolean("disable_switches", False)
        await self.until_reconciled()
        self.assertEqual(self.state(ZONE1), "off")
        self.assertIn(["turn_off", ZONE1], self.calls[first:])
        self.assertFalse(any(action == "turn_on" for action, _ in self.calls))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    with sandbox_network():
        unittest.main(verbosity=2)
