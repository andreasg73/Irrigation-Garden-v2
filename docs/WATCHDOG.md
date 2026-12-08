# Watchdog supervision and STOP reconciliation

The watchdog stays enabled when Master Control is OFF. It listens for startup, automation reload/re-enable and state changes in master, stop ownership, running flags, active output/cycle snapshots, manual backup, deadline, worker/manual/CANCEL scripts, starter `current`, and output mode. General state triggers intentionally include attribute changes.

The original cancellation predicate and `stop_in_progress == off` guard are retained. The change concerns when they are evaluated. A serialized runner checks live state and waits for a relevant event or five seconds only while work or residual state remains. Once idle, the runner exits and no periodic trigger remains. A stale deadline alone does not keep idle supervision running: the existing deadline check applies to a captured output. One additional queued run closes the final-check/exit race without interrupting an in-flight cancellation. Each evaluation yields via a one-millisecond delay so already-scheduled sibling listeners can publish start/stop ownership; HA optimizes a zero delay away. Event checks are immediate in the automation sense, not hard real-time guarantees.

Master OFF and shutdown still use the same serial CANCEL executor. An unresolved physical STOP retains the latch and an output ledger. The watchdog retries an abandoned STOP without dropping the latch or starting a competing CANCEL.

## Validation

`python tools/test_watchdog.py` loads the real engine in a disposable native HA fixture with allowlisted virtual valve services. Run in an isolated environment with networking disabled. It covers idle OFF/ON, active polling, event and elapsed-time deadlines, worker/manual failure, backup and residual flags, stop release, unavailable output/retry, recoverable CANCEL failure, repeated start/stop and restored startup state. Existing runtime, shutdown and output-mode suites cover the interacting engine paths. Current CI and support target HA 2026.12.1; older results below are historical and do not impose a runtime version gate.

Reports record the tested HA version and source hashes. A successful virtual OFF action validates HA control flow, not physical water flow. Seeded crash-restoration tests exercise HA helper restoration; they do not prove that every helper update was durably saved before sudden power loss.

## Deployment gate

Release 0.4.1 introduced event-driven idle supervision; release 0.4.2 adds the STOP reconciliation described below. Updating an existing installation still requires the checks below. Do not copy the full package over an existing customized installation. Before deployment:

1. Review the exact PR commit and successful CI results, including the target HA version.
2. Compare the loaded automation and on-disk package with the reviewed baseline; preserve local customizations.
3. Keep a backup of the affected file and the previous release. Confirm master OFF, no worker/manual/CANCEL, no pending starter, no running flags, no stop in progress and no active output/cycle/backup.
4. Confirm the mapped relays report OFF and establish how physical closure is verified. Entity state alone is not hydraulic confirmation.
5. Obtain approval for the concrete production change and reload plan. Automations reload can affect unrelated in-flight automations; it is not an isolated watchdog restart. Validate the candidate in a separate config before writing it, then validate the live config before an approved reload.
6. After an approved deployment, read back the loaded watchdog, inspect its trace and verify idle behavior. Roll back by restoring only the saved file and performing the approved reload, not a full HA backup restore.

The regression fixtures perform no physical valve operation. A release or deployment is not evidence of physical valve closure.

## STOP reconciliation and optional controller limits

- The watchdog still has one running check and one queued check (`queued`, `max: 2`,
  `max_exceeded: silent`). Its last 30 trace attempts are retained for diagnosis.
  A dropped wake or a trace is not a physical confirmation.
- The diagnostic observer follows the actual `irrigation_zoneN_switch_entity_id`
  assignments (up to 16, valid switch IDs only). It reevaluates at startup, automation
  reload and reported changes, including recovery from `unavailable`. It records
  `orphan_output_detected` but never closes a relay or starts a cycle. It uses no idle
  periodic trigger. A valid live worker, the captured matching output, physical
  output mode, permission to run and a valid future failsafe deadline distinguish
  an owned output. Missing, invalid and expired deadlines never confer ownership.
  The watchdog enforces the deadline independently. Do not assign shared switches.
- CANCEL remains the only single-mode STOP cleanup. New starts stay inhibited
  while STOP is latched. The HA-restored `sensor.irrigation_stop_ledger` retains
  the full STOP obligation, including configured but missing switches, the captured
  output, and already-tracked IDs even if their mappings change. Missing/unknown/
  unavailable are never acknowledged as OFF and are not commanded blindly.
  The retry waits for feedback when only disconnected outputs remain, but a
  newly mapped relay wakes reconciliation even if all previous outputs are offline. A bad or
  retired mapping can intentionally leave STOP pending; verify the physical output
  independently and restore reliable state reporting rather than clearing the guard.
- Switching to simulation dispatches no switch calls and does not erase the ledger
  or release a pending physical STOP. Normal HA restart restores both ledger and
  latch; HA restore-state is not crash-proof if power is lost before it flushes.
  Reported OFF is not physical proof. Keep device-local safeguards independent.
- Set `input_number.irrigation_max_effective_zone_minutes` to **34** for a controller
  with a locally enforced 35-minute limit. The setting is per installation, restored
  by HA, and **0 disables the optional cap** for existing users. The comparison uses
  the final duration after schedule/weather/testing adjustments. An oversized
  duration aborts the cycle before its zone timer or ON command, is logged, and is
  not silently shortened. A confirmed output that goes OFF or loses availability
  while its timer is still active aborts the physical cycle via Master OFF, with no
  automatic retry ON or advancement to the next zone.
- `script.irrigation_begin_service_mode` opens a 40-minute diagnostic exception
  only with Master OFF, STOP clear and no worker. The timer is not restored after
  restart and cannot be renewed through this script while active. Cancel the timer
  to end the exception early; at expiry an output still ON is reported. In the
  service window the package will not start physical watering; explicit STOP still
  works. Keep Master OFF during manual work. No ESPHome configuration or firmware is
  included, and the window does not change any firmware limit. Treat the raw timer
  service like other administrative controls; use the script, not direct timer edits.

### Deployment and rollback

Use the isolated virtual-valve suites first; do not use a production relay to
verify error paths. Before a separately approved deployment, ensure all outputs
are confirmed OFF and the controller is reachable, keep Master OFF, and capture a
HA configuration backup. If rollback is needed, stop watering and independently
verify closure first. Restore the package/bundle from the previously installed
release or revert the PR in Git, check config, and reload/restart as appropriate.
If a STOP remains pending, investigate the device rather than clearing the lock to
make the UI look idle. Recheck all mapped OFF states and schedule configuration
before enabling Master; there is no firmware change to roll back.
