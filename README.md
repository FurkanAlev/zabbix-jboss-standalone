# JBoss AS 7 standalone by Zabbix agent

**v1.3.0** · [MIT License](LICENSE) · Zabbix 8.0 · Linux · Python 3.9+

A Zabbix 8.0 template for a standalone JBoss AS 7 server on Linux. It reads one local JSON snapshot, discovers standard JDBC pools and collects process metrics through a Zabbix agent. No credentials, Java Gateway, remote JMX or new management listener are required by this design.

[Template YAML](template_jboss_standalone.yaml) · [Previews](#dashboard-previews) · [Installation](#install-on-a-new-linux-host) · [Host macros](#host-macros) · [Dashboard](#dashboard-guide) · [Alert rules](ALERTS.md) · [Changes](CHANGELOG.md)

[![Overview with server status, memory utilization gauges and four JDBC pools](docs/images/overview.png)](docs/images/overview.png)

*Illustrative dashboard with synthetic data. Select a preview to open it at full resolution.*

| Monitored area | What you get |
|---|---|
| Host and JVM | 35 items, including the snapshot, and 9 triggers |
| JDBC | 27 item prototypes and 4 trigger prototypes for each discovered standard pool |
| Dashboard | 4 pages, 31 widgets and 8 historical graph panels |
| Configuration | 15 template macros with host and pool overrides |

## Choose your starting point

- **First deployment** — Review [scope](#scope) and [install the collector](#install-on-a-new-linux-host). Import the template, link the host and verify the host macro values.
- **Compatible snapshot already available** — Check read permissions and the snapshot schema. Set the snapshot path and process selector under [host macros](#host-macros). Reuse the existing collector.
- **Version 1.2.1 already installed** — No action is required. This repository package includes the same YAML, collector, units and tests as the 1.2.1 release.

## Upgrade

**From v1.2.1** — No template reimport is needed. For optional local maintenance see [Upgrade or remove the local collector](#upgrade-or-remove-the-local-collector).

**Upgrade from 1.2.0 or 1.1.0**. Export your installed template to a private backup first. In Data collection → Templates → Import, use `template_jboss_standalone.yaml`. Enable **Update existing** for template dashboards. Keep **Delete missing** and **Create new** off for this upgrade. Check that the preview only changes the dashboard pages. Any dashboard edits made locally may be replaced on every linked host. Retain the template link, host overrides, agent and timer. Roll back by importing your saved export with dashboard updates enabled. For an upgrade from 1.0.0 also follow [the trigger upgrade steps](ALERTS.md).

## Reading a pool under load

Consider a synthetic pool with 40 configured slots, 12 open physical connections and 33 available permits. If the server omits InUseCount and reports free permits in AvailableCount, the collector estimates 7 checked-out connections, 5 idle connections and 17.5% utilization. Verify the meaning of these counters for your server before interpreting the estimates. A validity flag of 1 means the collector accepted the counters. A successful SQL transaction requires a separate check.

## Scope

- One standalone instance per monitored host, one snapshot and one set of process selectors. The CLI must support AS 7 management operations and local authentication.
- Python 3.9+ with the standard library, systemd, a compatible JDK and a Zabbix agent with passive checks. For active-only monitoring, use active checks for the snapshot and the three process items in a separate template copy.
- Standard data-source resources only. XA and domain mode are outside this release. No compatibility claim is made for arbitrary WildFly or EAP versions. Resource names must match `[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}`. The first 32 eligible datasources in sorted order are collected. Check the skipped count.
- Heap, non-heap, uptime, threads, process count, resident memory, CPU, JDBC statistics, connection availability, turnover and estimated utilization. Class memory and the two GC slots are optional. The dashboard has four pages and 31 widgets. Unconfigured optional series stay empty.
- A connection pool metric does not verify a SQL transaction. Use a separate application check to validate requests.

## How it works

The timer runs the local collector under the application service account. The collector only issues read operations to the loopback CLI and atomically replaces a group-readable file. The agent reads the file. Zabbix processes dependent items and discovery. A warm collection normally starts one CLI process. Cold discovery, datasource changes and fallback can require additional calls.

Zabbix host macros configure selection and alerts. They do not issue shell commands or reconfigure the local service. Set paths, the management port and Java options locally. The datasource filter in Zabbix limits discovery, not which names reach the Zabbix server. Never commit real snapshots, local overrides, host exports or credentials.

## Install on a new Linux host

### Automatic setup

Use a root-owned working directory on the JBoss host. Download the [v1.3.0 release ZIP](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/download/v1.3.0/zabbix-jboss-standalone-v1.3.0-MIT.zip) and compare its SHA-256 with the digest on the [release page](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/tag/v1.3.0) before extracting it into a new directory. The ZIP contains the template and both setup scripts. The YAML alone cannot install the collector.

Run these commands as root in the extracted project directory. Review the scripts first. If the template is already linked, temporarily set `{$JBOSS.ALERTS.ENABLED}` to `0` **on this host only** while you verify collection.

```bash
sha256sum -c SHA256SUMS &&
python3 -B -m unittest discover -s tests &&
bash install.sh --check
```

The default action is a read-only check. It launches the local CLI under the application account and prints the detected settings, readable pool names, validity count and host macros. Keep this output private. The check creates no persistent files or services. It requires Bash, systemd, `ss`, Python 3.9+ at `/usr/bin/python3`, one non-root standalone JVM, one separate non-root Zabbix agent identity and at least one readable standard datasource. It checks the pinned collector and service files before use.

**After CHECK OK**, confirm the expected process, native port and datasource list. For a new installation run the following.

```bash
bash install.sh --install
systemctl list-timers zabbix-jboss.timer
journalctl -u zabbix-jboss.service -n 12 --no-pager
```

Setup repeats the checks, writes the files listed below, validates the systemd units and runs a one-shot collection. It checks the snapshot as the agent account before enabling one timer. It does not restart JBoss or the agent. If activation fails it attempts to undo its changes. Inspect the journal if the check fails. A successful one-shot service becomes inactive between runs.

Import and link the YAML only if needed. Under **Data collection → Hosts → Macros**, use the printed process user and snapshot path. The default include expression discovers every supported pool. Set an exact required name only if a specific pool must always exist. After two collection cycles check that the snapshot timestamp advances, the Java process count is 1, the server is running and expected pools have fresh counters. Restore the previous alert setting after verification. The local read test cannot verify server-to-agent connectivity.

**Overrides for a new installation.** Setup reads the standard native socket binding and port offset from the selected standalone XML, checks JVM properties and falls back to port 9999. It verifies that the JVM owns a matching listener. For a custom controller, set `MANAGEMENT_PORT` to the actual native port. To skip unsupported prepared statement cache counters, use `COLLECT_JDBC=0`. Repeat any overrides with both commands, for example `MANAGEMENT_PORT=10099 bash install.sh --check` then `MANAGEMENT_PORT=10099 bash install.sh --install`. Unrecognized GC or class memory resources remain unconfigured. Use the manual steps below for custom identities, paths or settings.

### Upgrade or remove the local collector

- **Already on v1.2.1** — The YAML, collector and unit examples are unchanged. No upgrade is required. Keep any working legacy installation in place.
- **Standard layout** — `bash install.sh --check` detects the existing service. `bash install.sh --upgrade` backs up the five installed files under `/var/backups/zabbix-jboss/`, keeps the environment file unchanged, refreshes the stock code and units, tests collection and enables the timer. If the operation fails, setup attempts to restore the previous files and timer state. The backup contains local configuration. Keep it private.
- **Removal** — Run `bash uninstall.sh --check` first, then `bash uninstall.sh --remove` only to remove the verified installation. It backs up the five files, stops and disables the collector timer, removes the local collector, environment, unit files, tmpfiles rule and runtime snapshot, and retains backups. Zabbix host settings and history remain in place. Adjust monitoring before removal to avoid stale-data alerts.
- **Other layouts** — Both operations require the stock v1.2.1 or v1.3.0 layout, simple environment entries and matching unit contents and file modes. The scripts refuse legacy `jboss-monitor` installations, custom units, conflicting paths or systemd overrides. Do not run a second timer alongside an existing collector.

The installer tests simulate service operations and rollback. Run the local check before making changes on a real host.

### Manual alternative

If this collector is already running, go to [Upgrade](#upgrade) instead. The files below use example paths. Set the Linux account, agent group and environment for the target machine before enabling the timer.

1. Adapt the example names below. The service user must already have local CLI access. The group must be the agent's group. Check that the target files are unused or back them up before an upgrade. Run the shell commands as root from the repository root.

```bash
APP_USER=appserver
AGENT_GROUP=zabbix
AGENT_USER=zabbix
id "$APP_USER"
id "$AGENT_USER"
getent group "$AGENT_GROUP"
python3 -B -m unittest discover -s tests -v
install -d -o root -g root -m 0755 /opt/zabbix-jboss /etc/zabbix-jboss
install -m 0755 -o root -g root collector/jboss_snapshot.py /opt/zabbix-jboss/
install -m 0600 -o root -g root collector/collector.env.example /etc/zabbix-jboss/collector.env
```

2. Edit `/etc/zabbix-jboss/collector.env`. Set JBOSS_HOME to the installation root and JAVA_HOME if the CLI needs it. The controller uses IPv4 loopback with MANAGEMENT_PORT. Use the same SNAPSHOT file as the agent macro. Changing its directory also requires adapting the tmpfiles rule. The example does not contain authentication secrets. Keep the environment file root-owned.

To identify optional names, connect as the service user with `bin/jboss-cli.sh --connect` and run these read operations.

```text
/core-service=platform-mbean/type=memory-pool:read-children-names(child-type=name)
/core-service=platform-mbean/type=garbage-collector:read-children-names(child-type=name)
/subsystem=datasources:read-children-names(child-type=data-source)
```

Set CLASS_POOL, OLD_GC and YOUNG_GC to the exact corresponding management resource names if available. Leave unsupported fields empty. Set COLLECT_JDBC=0 if prepared statement cache statistics are unavailable. The core pool statistics must be readable.

3. Install and validate the units. Use a simple existing Linux account name and group. If your environment uses directory-service identities, adapt the unit and tmpfiles entries directly instead.

```bash
install -m 0644 systemd/zabbix-jboss.service systemd/zabbix-jboss.timer /etc/systemd/system/
sed -i "s/^User=appserver$/User=$APP_USER/" /etc/systemd/system/zabbix-jboss.service
printf 'd /run/zabbix-jboss 2750 %s %s -\n' "$APP_USER" "$AGENT_GROUP" > /etc/tmpfiles.d/zabbix-jboss.conf
systemd-tmpfiles --create /etc/tmpfiles.d/zabbix-jboss.conf
systemd-analyze verify /etc/systemd/system/zabbix-jboss.service /etc/systemd/system/zabbix-jboss.timer
systemctl daemon-reload
systemctl start zabbix-jboss.service
journalctl -u zabbix-jboss.service -n 12 --no-pager
stat -c '%U %G %a %n' /run/zabbix-jboss /run/zabbix-jboss/snapshot.json
runuser -u "$AGENT_USER" -- cat /run/zabbix-jboss/snapshot.json | python3 -c '
import json, sys, time
s = json.load(sys.stdin)
print("Age in seconds", int(time.time()) - s["ts"])
print("Running", s["running"], "Skipped", s["skipped"], "Pools", len(s["pools"]))
print("Optional counters", s["extended"])
'
```

Use your configured snapshot path if it differs. The last command prints a short summary and omits pool names. Expect directory mode 2750 and file mode 640. Verify the correct owner, group, a recent ts, running=1, expected pools and skipped=0. A successful oneshot unit returns to inactive. If the CLI batch fails the collector retries core metrics. When the core pool batch also fails, JVM data can still be present with empty pools and skipped resources. Inspect the journal and each datasource's statistics. A total collection failure leaves the previous file in place.

4. Enable collection after the one-shot check passes.

```bash
systemctl enable --now zabbix-jboss.timer
systemctl list-timers zabbix-jboss.timer
```

5. Import `template_jboss_standalone.yaml` through **Data collection → Templates → Import** with **Create new** enabled. Leave **Delete missing** off. Inspect the preview. Apply host overrides in **Data collection → Hosts → Macros** and link **JBoss AS 7 standalone by Zabbix agent**. Keep any existing host monitoring in place. A host needs a working Zabbix agent interface.

## Host macros

| Macro | Default | What to change |
|---|---|---|
| `{$JBOSS.SNAPSHOT}` | `/run/zabbix-jboss/snapshot.json` | Agent-readable local file |
| `{$JBOSS.PROC.NAME}` | `java` | Process name |
| `{$JBOSS.PROC.USER}` | `appserver` | Application service account |
| `{$JBOSS.PROC.REGEX}` | `org\.jboss\.as\.standalone` | JVM command line selector. Verify exactly one match |
| `{$JBOSS.DS.MATCHES}` | `.*` | Include matching datasource names |
| `{$JBOSS.DS.NOT_MATCHES}` | `^$` | Exclude matching names |
| `{$JBOSS.DS.REQUIRED}` | `*` | Optional exact name of one expected pool. Asterisk disables the missing-pool check |
| `{$JBOSS.POLL}` | `30s` | Agent file polling interval |
| `{$JBOSS.STALE}` | `4m` | Age and no-data limit. Keep clocks synchronized |
| `{$JBOSS.POOL.WARN}` | `80` | Pool warning threshold, five recent samples |
| `{$JBOSS.POOL.HIGH}` | `95` | Pool high threshold, three recent samples |
| `{$JBOSS.HEAP.WARN}` | `85` | Heap warning threshold, ten recent samples |
| `{$JBOSS.CLASS.WARN}` | `90` | Class memory warning when a finite maximum is available |
| `{$JBOSS.OPTIONAL.ALERT}` | `1` | Enable the optional statistics completeness alert |
| `{$JBOSS.ALERTS.ENABLED}` | `1` | Set to 0 during a side-by-side validation to suppress template trigger conditions |

Example for a host with two pools. Set the include expression to `^(Orders|Search)$`, required name to `Orders` and optionally `{$JBOSS.POOL.WARN:"Search"}` to `75`. Keep warning below high. Exclusions affect discovery. The required-name check independently looks for a readable AvailableCount. Resources lost through discovery expire after 30 days. Review filters before applying them to established hosts.

## Verify collection

- Check **Monitoring → Latest data** for the snapshot timestamp, state, process count, readable datasource list and current values per pool. The master snapshot has zero history. Look for recent dependent values. Unchanged snapshots are discarded. The timer cadence is separate from the polling interval. Windowed triggers assume one fresh sample per minute.
- Compare the graph with the current CLI sample. Open the host dashboard **JBoss standalone pools and JVM**. Give rate items at least two fresh samples.
- The collector prefers InUseCount if present. Otherwise it estimates busy connections as maximum pool size minus available permits. Validate that interpretation on your implementation. Inconsistent or missing limits disable the estimate. ActiveCount may include idle connections. TimedOut alone cannot establish a failed client request.
- A compatible existing snapshot can be reused by overriding only the file path and host selection macros. The template also recognizes older cms, parnew and perm fields. Keep a single scheduled writer for each snapshot. Reuse an existing compatible timer on dashboard upgrades. To roll back, restore the earlier snapshot macro and monitoring configuration. Keep the old history until retention requirements are satisfied.
- When migrating from an unrelated template, data stored under unrelated keys is not transferred. Do not publish a fresh export of a configured host or the generated JSON.

## Dashboard previews

These illustrations follow the widget layout in v1.2.1. All names and measurements are synthetic. The examples use the same one-hour window and four pools. The [overview](docs/images/overview.png) shows Reports at 82.5% utilization with 7 of 40 slots available. The detailed pool graphs below follow Orders.

### JVM Performance

Compare the heap growth and collection cycles with thread counts and garbage collection time. The final heap value is 3.40 GB out of 8 GB, matching the 42.5% gauge on the overview.

[![JVM Performance showing heap allocation, utilization, threads and garbage collection over one hour](docs/images/jvm-performance.png)](docs/images/jvm-performance.png)

### JDBC Connection Pools

Orders has 78 open physical connections. An estimated 62 are checked out and 16 are idle. Its 38 remaining permits include the potential for additional physical connections.

[![JDBC pool rankings and Orders capacity, physical connections, timing and turnover graphs](docs/images/jdbc-connection-pools.png)](docs/images/jdbc-connection-pools.png)

### Diagnostics

The collector recorded a snapshot 12 seconds before the agent reading. The four readable datasources each have a valid estimate.

[![Diagnostics showing one Java process, zero skipped datasources and four valid pool estimates](docs/images/diagnostics.png)](docs/images/diagnostics.png)

## Dashboard guide

Open **JBoss standalone pools and JVM** on a linked host. The four pages contain 31 widgets. Upgrading from 1.2.0 changes the dashboard pages only. Item keys, UUIDs, discovery, graph definitions, alert rules and host macros stay intact. The dashboard uses the data already collected by the agent.

| Page | What to check |
|---|---|
| Overview | Check the server status and sample time, then compare uptime, process CPU and RSS with the memory gauges. The two pool lists rank the highest estimated usage and the lowest available capacity independently. |
| JVM Performance | Compare heap, thread count and GC rates with the four historical graphs. A missing finite memory limit may leave a gauge empty. |
| JDBC Connection Pools | Check estimated busy and idle connections by pool name. Each list has its own ordering. Use the four graphs to assess capacity, physical connections, latency and turnover. |
| Diagnostics | Check status, process count, skipped pools and optional counters. Compare snapshot time to the current clock. The management state card retains the original server text, including maintenance states. Verify the pool names and estimate validity. |

### Reading the dashboard

The gauges and JDBC utilization bar use the fixed visual bands below. Trigger macros, per-pool overrides and recovery windows continue to govern actual alerts. Adjust visual thresholds in the widget editor if your site needs different bands.

| Metric | Teal | Amber | Red |
|---|---|---|---|
| Heap | Below 85% | 85% to below 95% | 95% and above |
| Non-heap and class memory | Below 90% | 90% to below 95% | 95% and above |
| Estimated pool usage | Below 80% | 80% to below 95% | 95% and above |

The last sample controls each status tile. A stale snapshot can still show RUNNING. Check its timestamp and **Monitoring → Problems**. NOT RUNNING indicates that the reported state differs from running. Review the exact state in Diagnostics. INCOMPLETE means at least one optional counter group was unavailable. It does not establish an outage.

Status tiles and readable names use the Zabbix 8.0 item description macro function `regrepl`. Check these labels on a linked host with fresh data. The template editor may show the expression before a host is selected. The raw readable-pool item retains its original delimiters for exact matching. The visible list includes readable resources even if a discovery filter excludes them. For long lists use **Latest data**.

Each ranked panel shows up to five results. An earlier estimate can remain visible when new estimates become unavailable. Confirm a recent validity flag of 1 for that pool before interpreting the percentage. For a flag of 0 check AvailableCount and configured limits. The graphs follow the dashboard period. Status cards use the latest data.

### Import checks

1. Open the host dashboard and compare the labels, timestamps and pool names to Latest data.
2. Confirm integer thread and process counts. Check that the three arcs and pool utilization bar match the bands above.
3. Change the graph period from one hour to 15 minutes. Check the four graphs on each performance page and all five ranked panels across the dashboard.
4. If a local installation renders a literal expression on the host, export the dashboard configuration privately for comparison. Roll back with the saved template export if needed.

Offline checks validate the export, layout, selectors, sample labels and trigger behavior model. They cannot confirm live UI rendering or alert delivery.

[Zabbix 8.0 gauges](https://www.zabbix.com/documentation/8.0/en/manual/web_interface/frontend_sections/dashboards/widgets/gauge) · [Macro functions](https://www.zabbix.com/documentation/8.0/en/manual/config/macros/macro_functions) · [Template export](https://www.zabbix.com/documentation/8.0/en/manual/config/xml_export_import/templates)

## Validation coverage

The collector and a single standard datasource were exercised on a standalone AS 7.1 installation. The 1.2.1 Overview and Diagnostics pages were visually checked on Zabbix 8.0 with normal values. Other dashboard layouts, multiple pools, fallback cases and warning-to-critical transitions have offline checks. Test your own deployment before enabling notifications. Production outage handling, notification delivery and every JVM implementation are outside this validation.

## Reporting issues

Use synthetic pool names and numerical samples. Include the versions, affected item key and a short reproduction. Keep real snapshots, local environments, host exports and console captures private.

## Tests and references

Run `python3 -B -m unittest discover -s tests -v`. Template tests use optional PyYAML. The file permission check runs on POSIX. All fixtures are synthetic. Runtime collection has no external Python dependency.

[JBoss CLI statistics](https://docs.jboss.org/author/display/AS71/Admin%20Guide.html) · [Zabbix host macros](https://www.zabbix.com/documentation/8.0/en/manual/config/macros/user_macros) · [Discovery](https://www.zabbix.com/documentation/8.0/en/manual/discovery/low_level_discovery) · [Context macros](https://www.zabbix.com/documentation/8.0/en/manual/config/macros/user_macros_context)

## License

This project is distributed under the [MIT License](LICENSE).
