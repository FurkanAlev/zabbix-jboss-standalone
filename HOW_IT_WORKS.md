# How it works — Architecture, security and server impact

[Quick start](QUICKSTART.md) · [Template reference](README.md) · [Alert rules](ALERTS.md) · [FAQ](#frequently-asked-questions)

This guide covers the standard v1.3.2 installation on Linux with one JBoss AS 7 standalone JVM and a Zabbix 8.0 agent. **Installation adds a scheduled task and local files. Routine collection reads JBoss statistics and replaces one JSON file.** Setup leaves JBoss and the Zabbix agent running.

| What do you need to decide? | Start here |
| --- | --- |
| Can I run this on a production host? | [Source review](#before-you-install) · [Privileges](#security-considerations) · [Resource use](#server-impact) |
| What will be installed? | [Commands](#installation-process) · [Paths](#files-and-directories) · [Removal](#upgrade-and-removal) |
| Why is a graph empty or out of date? | [Collected metrics](#collected-metrics) · [Data delivery](#zabbix-integration) · [Troubleshooting](#failure-handling) |

## Architecture overview

Two independent schedules connect through a file. The timer controls when JBoss is queried. The Zabbix server or proxy controls when the agent reads the result.

```mermaid
flowchart TD
    subgraph Host["Linux application host"]
        Timer["systemd timer"] -->|"About every 60 s"| Collector["Python collector"]
        Collector <-->|"Runs CLI and reads counters"| CLI["Short-lived Java process"]
        CLI <-->|"Local management reads"| JVM["JBoss AS 7"]
        Collector -->|"Replaces"| File["snapshot.json"]
        File -->|"File contents"| Agent["Zabbix agent"]
        OS["Linux process counters"] --> Agent
    end
    Agent <-->|"Passive checks and replies"| Server["Zabbix server or proxy"]
    Server --> Items["Dependent items and pool discovery"]
    Items --> Views["Dashboards and triggers"]
```

### Before you install

Review the files from the same revision you plan to run. The [quick start](QUICKSTART.md) includes both archive and extracted-file checks. For a release archive, use the `SHA256SUMS` **inside that archive**. The manifest on `main` changes with the documentation.

| Source | What to inspect |
| --- | --- |
| [install.sh](install.sh) and [uninstall.sh](uninstall.sh) | Accepted options and the Python entry point |
| [setup/jboss_setup.py](setup/jboss_setup.py) | Root operations, process detection, file writes, backups and rollback |
| [collector/jboss_snapshot.py](collector/jboss_snapshot.py) | Management commands, selected fields, fallback and JSON publication |
| [Service](systemd/zabbix-jboss.service), [timer](systemd/zabbix-jboss.timer) and [tmpfiles rule](systemd/zabbix-jboss.conf) | Runtime account, restrictions, schedule and boot behavior |
| [Zabbix template](template_jboss_standalone.yaml) | Agent keys, discovery filters, preprocessing and triggers |

## Pre-installation checks

`bash install.sh` defaults to `--check`. Run it as root from a trusted copy. It performs live reads without installing units or publishing a new snapshot.

1. Check Linux, Python 3.9+, system tools and the embedded hashes for the collector, service and timer. Check for conflicting paths, legacy units and systemd overrides.
2. Read `/proc` to identify one standalone JVM, its account, JBoss home, Java executable and a separate non-root agent identity. Both Agent and Agent 2 are supported.
3. For a new installation, use `MANAGEMENT_PORT` if supplied. Otherwise inspect the selected standalone XML as the JBoss user, JVM properties and port offset. The default native port is `9999`. Check the listener and owning PID with `ss`.
4. Run the CLI as the JBoss user. Discover supported class memory and GC resources on a new host, then test live JVM and standard datasource counters. Setup stops on missing pool data, skipped pools or incomplete extended collection.
5. Print required host overrides, inherited defaults and optional alerts. Enter any required changes in the Zabbix frontend.

## Installation process

| Command | Effect |
| --- | --- |
| `bash install.sh --check` | Probe the live JVM and report readiness. Temporary CLI files and processes may appear. |
| `bash install.sh --install` | Repeat preflight, write the files below, create the runtime directory, validate the units and reload systemd. Start the collector once, read the result as the agent and enable the timer if validation succeeds. |
| `bash install.sh --verify` | Inspect the installed files, identities, timer, last service result and existing snapshot. No new CLI session or snapshot is requested. |
| `bash install.sh --upgrade` | Back up and refresh a recognized installation, preserve the environment file, test collection and enable the timer. |
| `bash uninstall.sh --check` | List removal targets without deleting them. This is the default for `uninstall.sh`. |
| `bash uninstall.sh --remove` | Back up and remove the managed installation. See [what remains](#upgrade-and-removal). |

## Files and directories

| Standard path | Mode | Purpose |
| --- | --- | --- |
| `/opt/zabbix-jboss/` | `0755` | Root-owned program directory |
| `/opt/zabbix-jboss/jboss_snapshot.py` | `0755` | Collector executed by systemd |
| `/etc/zabbix-jboss/` | `0755` | Root-owned configuration directory |
| `/etc/zabbix-jboss/collector.env` | `0600` | Local paths, port, snapshot location and counter choices |
| `/etc/tmpfiles.d/zabbix-jboss.conf` | `0644` | Recreates the runtime directory at boot |
| `/etc/systemd/system/zabbix-jboss.service` | `0644` | One collection run |
| `/etc/systemd/system/zabbix-jboss.timer` | `0644` | Recurring schedule |
| `/run/zabbix-jboss/` | `2750` | JBoss user and agent group, with group inheritance |
| `/run/zabbix-jboss/snapshot.json` | `0640` | Latest published measurements |

Enabling the timer also creates a systemd enablement link. Upgrade and removal create private backups under `/var/backups/zabbix-jboss/`.

## File permissions

Root owns the installed code, configuration and unit files. Systemd reads `collector.env` and supplies the settings to the collector. The installer substitutes the detected application user and agent group for the examples in the repository.

The JBoss account owns the runtime directory and snapshot. The setgid directory gives new files the agent group. Members of that group can read the snapshot, including pool names. Review group membership before deployment. If access fails, check ownership and modes before changing permissions.

## Systemd integration

The [timer](systemd/zabbix-jboss.timer) uses `OnBootSec=90s`, `OnUnitActiveSec=60s` and `AccuracySec=2s`. Installation also starts one immediate test run. The [service](systemd/zabbix-jboss.service) uses `Type=oneshot`, `TimeoutStartSec=58s` and `Nice=10`.

**An inactive service between runs is expected.** Look for an active timer, a successful last service result and a fresh snapshot. The Python process exits after each run.

## JBoss communication

The collector writes a temporary command file and starts `jboss-cli.sh` with `--controller=127.0.0.1:<port>` and local authentication. The management operations are `read-attribute`, `read-resource` and `read-children-names`. The collector allows 11 seconds per CLI invocation. On timeout it terminates the CLI process group it started. The application JVM is separate.

A warm run reuses the previous pool names and normally needs one CLI invocation. Cold discovery, pool changes or a failed batch can require more.

## Collected metrics

| Area | Values available when the server exposes them |
| --- | --- |
| State and freshness | Server state, running flag, JVM uptime in seconds, sample time, skipped pools and extended collection status |
| Memory | Heap, non-heap and optional class memory usage, committed bytes, maximum and percentage when a positive maximum exists |
| Threads and GC | Current, peak, daemon and total started threads. Optional young and old GC counts and elapsed collection time |
| Standard JDBC pools | Minimum and maximum size, active, available, in-use and peak counts, creations, destructions, timeouts, blocking and creation times |
| Prepared statements | Cache accesses, additions, deletions, current size, hits and misses. `COLLECT_JDBC=0` skips these cache counters while retaining pool reads. |

**Example.** A pool has a limit of 40, 12 active connections and 33 available permits. If `InUseCount` is absent, the collector estimates 40 − 33 = 7 busy connections, 12 − 7 = 5 idle and 7 / 40 = 17.5% utilization. It prefers `InUseCount` when available. Check how your server reports permits. A valid estimate only confirms that the counters passed consistency checks.

## Snapshot management

The collector writes a temporary file in the destination directory, sets mode `0640` and atomically replaces `snapshot.json`. Readers see a complete old or new file. A failed run can leave an old file in place. Check the sample timestamp `ts` even when the file exists.

The snapshot contains selected counters and datasource names. It excludes the raw CLI response. The collector keeps one current file. Zabbix retains item history according to the template and local retention settings.

## Zabbix integration

The stock template polls `vfs.file.contents` every 30 seconds via `{$JBOSS.POLL}`. It discards unchanged snapshots before processing dependent items and low-level discovery. Reading the same file twice creates no extra CLI work. Separate agent checks use `proc.num`, `proc.cpu.util` and `proc.mem` for process count, CPU and resident memory.

Discovery filters select which pools get items. **The full snapshot still reaches Zabbix**, including names excluded from discovery. Confirm receipt in **Monitoring → Latest data** by watching the snapshot timestamp advance across two collection cycles.

## Security considerations

- **Trust the application account.** The collector issues read operations while running with the existing JBoss account's permissions. Local CLI access may grant that account broader management privileges. Protect the application home and CLI scripts.
- **Review the existing listener.** The client connects through loopback. The listener check also accepts wildcard bindings. A successful preflight gives no assurance that remote access is blocked.
- **Review service restrictions.** The unit uses `NoNewPrivileges=yes`, a private temporary directory, `ProtectSystem=full`, kernel and control group protections, SUID/SGID restrictions, an empty capability bounding set and `UMask=0027`. See [systemd execution settings](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html).
- **Protect operational data.** Keep snapshots, environment files, backups and unsanitized logs private. The existing Zabbix agent configuration governs transport security. Review it separately.

## Server impact

Each CLI invocation launches a short-lived Java process alongside the application JVM. Startup uses CPU and memory. Management reads also consume JVM time. The collector writes a small command file and replaces the snapshot. Service events and errors can accumulate in the system journal.

To measure a pilot host, observe several normal cycles and a cold start under representative load. These read-only commands inspect the collector without launching another run.

```bash
systemctl list-timers --all zabbix-jboss.timer
systemctl show zabbix-jboss.service -p Result -p ActiveState -p CPUUsageNSec -p MemoryPeak
journalctl -u zabbix-jboss.service -n 20 --no-pager
```

Accounting fields depend on the systemd version, configuration and unit state. Missing or unavailable readings do not imply zero cost. Use host monitoring to capture short peaks during collection and compare them with the time between runs. The template's application JVM metrics alone can miss the separate CLI process.

## What the script does not do

- **JBoss** stays running with the same JVM flags, `standalone.xml`, deployments and pool settings. The collector never flushes pools or forces garbage collection.
- **Database** access stays with the application. The collector issues no SQL, tests no transactions and stores no database credentials.
- **Linux** keeps its existing packages, users, cron jobs and firewall rules. Setup opens no listener and leaves remote JMX settings unchanged.
- **Zabbix** configuration stays under operator control. Setup neither edits nor restarts the agent. It leaves template import and host macros to the administrator. The collector sends no external telemetry.

## Failure handling

An unsuccessful CLI batch can still produce a fresh snapshot with fewer counters. Check freshness and completeness separately.

```mermaid
flowchart TD
    Start["Check the timer and last result"] --> Fresh{"Fresh snapshot?"}
    Fresh -->|No| Log["Inspect journal and CLI access"]
    Fresh -->|Yes| Complete{"Expected counters present?"}
    Complete -->|No| Pools["Check skipped pools and optional counters"]
    Complete -->|Yes| Delivered{"Time advances in Latest data?"}
    Delivered -->|No| Agent["Check agent access, macros and polling"]
    Delivered -->|Yes| Done["Check discovery and alert rules"]
```

| Observation | Interpretation and next check |
| --- | --- |
| CLI batch fails | The collector can retry the base JVM reads and core pool counters. If the pool retry fails, it can publish JVM data only. Inspect `extended`, `skipped` and the journal. |
| Collection fails before publication | The previous file can remain. Check JBoss availability, the management port, local authentication and the timer. |
| `--verify` reports an old sample | The local check expects an age below 120 seconds and allows up to 5 seconds of future clock skew. The template uses a separate `{$JBOSS.STALE}` window of 4 minutes by default. |
| `--verify` reports `WARNING` | Inspect unavailable capacity estimates, exhausted pools or missing optional counters. Exit codes are `0` for healthy, `2` for warning and `1` for failure. |
| Local checks pass but graphs are empty | Check the actual snapshot path, process user, agent connectivity and discovery filters in Zabbix. See [verification steps](README.md#verify-collection). |

## Upgrade and removal

**Keep a working v1.2.1, v1.3.0 or v1.3.1 collector.** The v1.3.2 changes require no template reimport or service restart. Automatic maintenance expects standard files, modes and paths. Stop and inspect legacy `jboss-monitor` installations, overrides or custom units before proceeding. Avoid a second timer writing to the same snapshot.

For a recognized installation, upgrade and removal first back up the five managed files, then stop the monitoring timer and collector. Upgrade preserves `collector.env`, refreshes the managed code and units, tests collection and enables the timer. If a change fails, setup attempts rollback. Verify the files and timer state after any failure.

For removal, review `bash uninstall.sh --check` before running `bash uninstall.sh --remove`. Removal disables the timer, deletes the managed files and snapshot, reloads systemd and removes empty managed directories. Backups, the extracted package and Zabbix-side configuration remain. Coordinate alert handling before stopping collection. See [alert behavior](ALERTS.md).

## Frequently asked questions

<details>
<summary>Will setup restart JBoss or edit standalone.xml?</summary>

No. It can read the selected XML to resolve the native management port. The systemd reload refreshes unit definitions. The installer leaves the application running.

</details>

<details>
<summary>Why does setup need root? Does the collector keep those privileges?</summary>

Root inspects process ownership, manages system files and tests access under different identities. The systemd service runs as the detected JBoss user. Even the preflight drops privileges before calling the CLI.

</details>

<details>
<summary>Does this check database connectivity?</summary>

It reads JBoss pool counters. Use a separate application or transaction check to confirm that a request can complete successfully.

</details>

<details>
<summary>Why is the service inactive while the timer is active?</summary>

The service exits after each run. Check the last result and snapshot age with `bash install.sh --verify` from the extracted package.

</details>

<details>
<summary>What happens if JBoss stops or the snapshot goes stale?</summary>

The agent can still report process counts. Collection may fail and leave an old timestamp. Inspect the process and snapshot alerts together. [Trigger dependencies](ALERTS.md#dependencies) can suppress secondary problems.

</details>

<details>
<summary>Can I change the collection interval?</summary>

The local timer controls collection. The poll macro only changes agent reads. A custom timer requires manual maintenance because automatic checks reject modified units and overrides. Review the service timeout, freshness checks and [alert windows](ALERTS.md#decision-table) together.

</details>

<details>
<summary>Can I monitor multiple datasources?</summary>

Yes. The collector selects up to 32 eligible standard datasource names in sorted order. See [name restrictions](README.md#scope). Automatic setup requires readable statistics and zero skipped pools. With the default `{$JBOSS.DS.REQUIRED}=*`, no single pool is mandatory.

</details>

<details>
<summary>Can I use WildFly, JBoss EAP, domain mode or XA pools?</summary>

The documented target is standalone AS 7. Other versions need separate validation. Domain mode, XA datasources and multiple standalone JVMs on a host are outside the supported scope.

</details>

<details>
<summary>Do I need to change the agent configuration?</summary>

The standard template uses built-in passive checks. Confirm file access, passive connectivity and the host macros. Active-only environments require a separate template adaptation.

</details>

<details>
<summary>How much CPU and memory should I reserve?</summary>

Measure the CLI startup and service lifetime on your own JVM and host. See [server impact](#server-impact) for commands and measurement limits.

</details>

<details>
<summary>Can I remove the collector without deleting Zabbix history?</summary>

Yes. The [local removal procedure](#upgrade-and-removal) leaves Zabbix configuration and historical data alone. Review linked items and alerts separately.

</details>
