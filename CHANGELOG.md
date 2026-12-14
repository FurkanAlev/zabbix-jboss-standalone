# Change history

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
