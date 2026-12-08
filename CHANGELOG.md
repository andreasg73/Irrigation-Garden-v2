# Irrigation Garden v2 — changelog

## 0.4.2 - 2026-12-08

- Package the safety fixes from PR #11: a durable STOP ledger survives lost entities, remapping, HA restart and simulation. One CANCEL executor retries STOP and releases the latch only after every required output reports OFF.
- Keep event-driven idle monitoring and the existing queue settings; retain 30 watchdog traces. Diagnose orphan outputs and detect premature shutdowns.
- Add an optional effective zone-runtime limit and expiring service mode, without changing ESPHome protection. No installation-specific mapping or limit is shipped.
- Run the full native regression suite on HA 2026.12.1 with virtual outputs. Existing users should preserve their configuration and follow the deployment checks in `docs/WATCHDOG.md`.

## 0.4.1 — 2026-12-05

- Keep the output watchdog armed with event-driven idle supervision; use five-second waits only while watering, starting, stopping or retaining unresolved state.
- React to worker/manual completion, master, running flags, active snapshots, backup, deadline, output mode and starter ownership changes. Preserve the cancellation predicate, stop guard, startup cleanup and output acknowledgement rules.
- Serialize supervision without interrupting CANCEL and retain one queued wake across the final idle check. Add native virtual-valve watchdog regressions and rebuild the installer payload.
- Validated by native CI on HA 2026.10.2, 2026.11.3 and 2026.12.0. Physical-valve validation is installation-specific. See `docs/WATCHDOG.md` for limits and the deployment gate.

## 0.4.0 — 2026-11-29

Published as a regular GitHub Release with matching tag, integration manifest and installer version. Select **0.4.0** in Marketplace to follow numbered releases; `main` continues to track development commits. This release includes the changes below since 0.3.0b1.

- Keep the system toggle and red STOP button visible while idle, waiting and watering; increase touch targets to at least 52 px.
- STOP calls the existing cancellation script independently of cycle flags.
- Collapse unused activity/history rows, wrap last-run captions and zone names, and align today/yesterday columns on mobile.
- Rebuild both EN/PL dashboards and the Marketplace bundle; add mobile control regression contracts.
- Use patch numbers for fixes (0.4.1, 0.4.2) and minor numbers for new features (0.5.0). See [release procedure](docs/RELEASING.md).

- Use Marketplace in current installation guides; retain HACS filenames and explain the HA 2026.10.2 naming fallback.

- Add native CI coverage for Home Assistant 2026.10.2 and 2026.11.3, including the virtual-valve runtime suite.
- Document the 2026.11.3 backend compatibility checks and their limits.
- Record the actual Home Assistant version in runtime and output-mode race reports.

- Record watering decisions at the original engine branches: rain admission, waits, zone skips, captured base/selected times, enabled weather factors, bounds, testing/simulation and output faults/stops.
- Add a restored 64-entry journal and read-only EN/PL dashboard card. History uses captured values; ambiguous runtime/input mismatches are explicit. Existing valve actions, waits and safety guards are preserved.
- Add independent math/control-preservation contracts, journal DOM tests and native isolated HA coverage, including output-mode race regressions.

## 0.3.0b1 — first published beta, 2026-10-25

Published [GitHub Release 0.3.0b1](https://github.com/andreasg73/Irrigation-Garden-v2/releases/tag/0.3.0b1), pinned to tested commit `9ae31428dfc93e1291352356f991a53500bb165d`. The tag matches the integration manifest. In HACS, refresh repository data, enable beta releases if needed and select the numbered release; selecting `main` continues to track development commits. This publication supersedes earlier same-day notes that no release existed. No engine or Home Assistant settings changed.

Documentation maintenance, 2026-10-25: align instructions and help links with the default branch `main` and development version 0.3.0b1. No GitHub Release is published yet. Clarify HACS download versus package activation, retain migration instructions, update manual module registration, weather picker units, catalog totals (283 per language) and test descriptions. Original Kloggy attribution remains preserved. No irrigation-engine or active HA changes.

Weather diagnostics 0.3.0b1, 2026-10-25: weather entity pickers now show measurement/forecast/conditions, current value and unit, missing/unavailable/unknown sources, invalid types/units/values, and actual last report to HA separately from state/attribute updates. Report timestamps use a shared read-only template request with explicit refresh and a one-minute automatic throttle while mounted; errors and outdated snapshots do not produce a false report time. Existing searchable assignment, Save/Cancel and engine behavior are preserved. EN/PL catalogs and HACS payload updated; builds use portable UTF-8/LF output and ZIP paths. Git attributes enforce LF text checkouts and ZIP entries use canonical platform metadata, preserving exact published source bytes across Windows and Linux builds.

Documentation update, 2026-10-25: replaced the weather-source setup guide with EN/PL entity mappings, unit/period requirements, forecast-versus-measurement guidance and current outlook proxy behavior. Marked SmartWeather as an optional historical example while preserving its original body. No engine, dashboard or installation payload changes.

Based on original Kloggy HA-Irrigation-Version2, master `532f01b5e`, incorporating a modernization reference from tinkerfish PR #103 and subsequent changes.

- HACS custom-repository installation assistant 0.1.0b1 bundles the exact published original engine and EN/PL dashboard. Explicit package activation, migration instructions, versioned releases, update options and Repairs status; no automatic global YAML edits or actuator actions. See [HACS guide](docs/HACS_INSTALLATION.md).
- UI module 0.2.0b1 adds searchable entity assignment with explicit save/cancel, supported-domain/unit filters, active-watering and concurrent-edit guards, plus browser-local light/dark appearance for original cards and popups. The29 engine packages and original control structure remain unchanged. HACS serves/registers only the project-owned module; manual installs register it separately.
- HA 2026.10.2 syntax/schema compatibility; safe defaults for numeric filters and missing attributes.
- STOP/CANCEL and Master OFF stop active execution before closing outputs; manual-zone settings are restored from persistent snapshots.
- Output acknowledgment, bounded waits, active-output snapshots, watchdog and controlled shutdown/restart cleanup. Each service boundary rechecks output permissions.
- Package-owned automations selected by stable IDs, avoiding unrelated automations with similar names.
- Dynamic activity proxies for history, calendar-day history boundaries and dated rainfall/temperature data with missing-source handling.
- Replaced author-specific references such as `script.notify`, recipient-name entities and external weather descriptions with configurable project-owned helpers, notification/announcement/logging adapters and `sensor.irrigation_weather_outlook`. Unconfigured external adapters are skipped; no dummy measurements are created to hide missing-entity repairs. See [optional feature configuration](docs/OPTIONAL_FEATURES.md).
- Original 41 Lovelace source files compiled offline, with native zone-count conditions and compatibility fixes for current cards/popups.
- UTF-8 INI localization, EN/PL 248 messages each; displayed default names translated while custom names and canonical control values are preserved.
- Wrapping of long translated headings and settings labels.

The new public repository layout uses root-level original source directories, generic installation examples and portable build/test paths. It contains no exported state or valve mappings from the maintainer's HA instance.

Known scope: no physical production migration is demonstrated by publication; isolated tests and a safe live installation check do not guarantee hardware behavior during power loss or communication failure. Native dropdown options and some backend/Jinja values can remain English. Manual installation selects language at build time; the HACS assistant selects the bundled EN/PL dashboard in its wizard/options.
