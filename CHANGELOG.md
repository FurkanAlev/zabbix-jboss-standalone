# Change history

## 1.3.2

- Grouped macro guidance under three numbered headings with aligned values and ASCII separators for SSH sessions. All three installer commands use the same report.
- Listed detected pool names and marked the single-pool example as optional. Discovery and required-pool defaults stay unchanged.
- Added separate result panels and next steps. Successful installations show counts from the agent-readable snapshot. New-host preflight repeats supported environment overrides in the suggested command.
- Added terminal output tests and an example in the quick start. No template import, collector upgrade or restart is needed for working v1.3.1 installations.

## 1.3.1

- Added a [quick start](QUICKSTART.md) with release integrity checks, setup, host macros, dashboard validation and troubleshooting.
- Separated required host overrides, template defaults and optional alert choices in setup output. A single discovered pool remains optional.
- Added read-only `bash install.sh --verify` for standard installations, with separate healthy, warning and failure results. Added offline tests for local verification and guidance.
- Kept the v1.3.0 template, collector and systemd files unchanged. Existing working installations need no reimport or restart.

## 1.3.0

- Added check-first Linux installation for a single JBoss AS 7 standalone JVM. Setup detects the application account, JDK, native management port, agent identity, standard datasources and supported JVM counters.
- Added explicit installation, backed-up upgrade and removal commands. Setup validates the first snapshot as the agent account before enabling the timer.
- Added installer tests for detection, conflicts, environment preservation and rollback.
- Kept the v1.2.1 template, UUIDs, collector, service and timer unchanged. Existing working deployments need no changes.

## 1.2.1

- Added text labels for server state and optional counters. The Diagnostics page now shows the original management state alongside the status indicator.
- Displayed process, thread and skipped-resource counts as integers. Removed internal markers from the displayed list of readable datasources.
- Added visual ranges to memory gauges and the pool utilization bar. Shortened the pool rankings and hid repeated column headings.
- Preserved all 87 existing UUIDs. The only changes in the template since 1.2.0 are dashboard pages. No agent, collector, timer or service update is required.
- Added offline checks for labels, fixed color ranges, integer formatting and ranked panels.

## 1.2.0

- Organized the dashboard into Overview, JVM Performance, JDBC Connection Pools and Diagnostics.
- Added gauges and live-value cards while keeping all eight graphs.

## 1.1.0

- Revised trigger windows, recovery behavior and dependencies. Added replay tests for sample gaps and changes in pool usage.

## 1.0.0

- Introduced the standalone collector, standard datasource discovery, JVM and process metrics, host macros and systemd examples.
