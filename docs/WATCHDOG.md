# Watchdog supervision (0.4.1)

The watchdog stays enabled when Master Control is OFF. It listens for startup, automation reload/re-enable and state changes in master, stop ownership, running flags, active output/cycle snapshots, manual backup, deadline, worker/manual/CANCEL scripts, starter `current`, and output mode. General state triggers intentionally include attribute changes.

The original cancellation predicate and `stop_in_progress == off` guard are retained. The change concerns when they are evaluated. A serialized runner checks live state and waits for a relevant event or five seconds only while work or residual state remains. Once idle, the runner exits and no periodic trigger remains. A stale deadline alone does not keep idle supervision running: the existing deadline check applies to a captured output. One additional queued run closes the final-check/exit race without interrupting an in-flight cancellation. Each evaluation yields via a one-millisecond delay so already-scheduled sibling listeners can publish start/stop ownership; HA optimizes a zero delay away. Event checks are immediate in the automation sense, not hard real-time guarantees.

Master OFF, shutdown cleanup, output mode initialization, worker, manual restore and cancellation are not changed. The cancellation call retains supervision after recoverable service errors. Failed OFF acknowledgement retains the active output snapshot, so supervision retries. A stuck stop guard remains a pre-existing limitation: preserving it means the watchdog does not force overlapping CANCEL operations.

## Validation

`python tools/test_watchdog.py` loads the real engine in a disposable native HA fixture with allowlisted virtual valve services. Run in an isolated environment with networking disabled. It covers idle OFF/ON, active polling, event and elapsed-time deadlines, worker/manual failure, backup and residual flags, stop release, unavailable output/retry, recoverable CANCEL failure, repeated start/stop and restored startup state. Existing runtime, shutdown and output-mode suites cover the interacting engine paths. CI includes the two previous supported versions and HA 2026.12.0.

Reports record the tested HA version and source hashes. A successful virtual OFF action validates HA control flow, not physical water flow. Seeded crash-restoration tests exercise HA helper restoration; they do not prove that every helper update was durably saved before sudden power loss.

## Deployment gate

Release 0.4.1 contains this change. Updating an existing installation still requires the checks below. Do not copy the full package over an existing customized installation. Before deployment:

1. Review the exact PR commit and successful CI results, including the target HA version.
2. Compare the loaded automation and on-disk package with the reviewed baseline; preserve local customizations.
3. Keep a backup of the affected file and the previous release. Confirm master OFF, no worker/manual/CANCEL, no pending starter, no running flags, no stop in progress and no active output/cycle/backup.
4. Confirm the mapped relays report OFF and establish how physical closure is verified. Entity state alone is not hydraulic confirmation.
5. Obtain approval for the concrete production change and reload plan. Automations reload can affect unrelated in-flight automations; it is not an isolated watchdog restart. Validate the candidate in a separate config before writing it, then validate the live config before an approved reload.
6. After an approved deployment, read back the loaded watchdog, inspect its trace and verify idle behavior. Roll back by restoring only the saved file and performing the approved reload, not a full HA backup restore.

The regression fixtures perform no physical valve operation. A release or deployment is not evidence of physical valve closure.
