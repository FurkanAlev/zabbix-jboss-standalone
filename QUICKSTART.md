# Monitor your first JBoss AS 7 standalone server

[Release v1.3.1](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/tag/v1.3.1) · [Full reference](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/README.md) · [Alert rules](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/ALERTS.md)

**Start with all standard pools.** In a typical installation you only need to match the process user in Zabbix. A required pool is an optional alerting decision. You can make it later.

## 1. Check that this setup fits

| Where | What you need |
| --- | --- |
| JBoss host | Linux with systemd, Bash, `ss`, Python 3.9+ at `/usr/bin/python3`, a compatible JDK and root access for setup |
| JBoss | One running standalone AS 7 JVM under a non-root account, local CLI authentication and at least one standard datasource with readable pool counters |
| Zabbix | Zabbix 8.0, a running agent or Agent 2 under a separate non-root account, and a host whose passive agent checks already work |
| Download | `curl`, `mktemp` and `sha256sum` for the download steps below |

The collector was exercised on Debian with AS 7.1.1.Final, a PostgreSQL datasource and Zabbix Agent 2. Multiple pools were tested with synthetic data. This walkthrough requires passive agent checks. Domain mode, XA-only deployments and multiple standalone JVMs are outside its scope. Other JBoss EAP or WildFly versions need separate validation. The collector considers up to 32 eligible pool names. See [scope](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/README.md#scope) for name restrictions.

**Already have a collector?** If a working timer already writes a compatible snapshot, keep it and skip to step 4. Check its actual path. The YAML is unchanged from v1.2.1 and v1.3.0. Running only `--check` on a previous release counts as a new installation.

**Template already linked on a new host?** Open **Data collection → Hosts → your host → Macros → Inherited and host macros**. Record the effective `{$JBOSS.ALERTS.ENABLED}` value and whether it was inherited. For a quiet setup use **Change** to set it to `0` on this host and click **Update**. This suppresses template alarms. Restore it in step 5 or if you abandon setup.

## 2. Download and check on the JBoss host

Use a root Bash shell. This block downloads the complete ZIP into a new private directory, verifies it and extracts it. Keep the same shell open. The separate YAML download is for the Zabbix web interface.

```bash
work=$(mktemp -d /root/zabbix-jboss.XXXXXXXX) &&
cd "$work" &&
base=https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/download/v1.3.1 &&
pkg=zabbix-jboss-standalone-v1.3.1-MIT.zip &&
curl -fL --retry 3 -o "$pkg" "$base/$pkg" &&
curl -fL --retry 3 -o "$pkg.sha256" "$base/$pkg.sha256" &&
sha256sum -c "$pkg.sha256" &&
/usr/bin/python3 -I -m zipfile -e "$pkg" . &&
cd zabbix-jboss-standalone &&
sha256sum -c SHA256SUMS
```

Expect `OK` for the ZIP and every file. Stop on any failure. Review the scripts, then run the offline tests and preflight.

```bash
/usr/bin/python3 -B -m unittest discover -s tests &&
bash install.sh --check
```

Look for the test summary `OK`. Some tests simulate a CLI failure. Look for `CHECK OK` and confirm the application user, native port and expected pool names. The check reads live counters without installing a service. If the check suggests `--verify`, an installation already exists. Skip the install command and run the verification in step 3. If the check stops, see [troubleshooting](#if-you-get-stuck).

Read the three sections of the report before proceeding.

| Section | How to use it in step 4 |
| --- | --- |
| REQUIRED HOST OVERRIDES | Compare with effective values. For a stock installation with a different JVM user, the only required change is the process user. |
| KEEP TEMPLATE DEFAULTS | Leave these inherited unless you have a specific reason to override them. Check for old host overrides. |
| OPTIONAL ALERT SETTINGS | The names are choices. Keep the required-pool check off unless a particular datasource must exist. |

Keep host-specific output private. The installer cannot read or change your Zabbix host settings.

## 3. Install and verify locally

For a new installation only, run the block below. Repeat any `MANAGEMENT_PORT` or `COLLECT_JDBC` overrides used during the check with `--install`.

```bash
bash install.sh --install &&
systemctl is-active zabbix-jboss.timer &&
systemctl list-timers zabbix-jboss.timer --no-pager
```

Expect `SETUP OK` and an active timer. The one-shot service can show `inactive (dead)` between successful runs. The timer runs about once a minute. Installation does not restart the JVM or agent. Check the installed standard layout from the same extracted directory.

```bash
bash install.sh --verify
```

This read-only check inspects the installed files, timer, service result and running identities. It reads the existing snapshot as the agent account and checks JVM and JDBC data without launching the CLI or writing a new snapshot.

| Local status | Meaning |
| --- | --- |
| HEALTHY (exit 0) | Continue to step 4. Server or proxy delivery still needs confirmation in step 5. |
| WARNING (exit 2) | Review the reported capacity or optional counters before relying on them. |
| FAILED (exit 1) | Resolve the reported failure and repeat verification. A snapshot must be less than 120 seconds old and no more than 5 seconds ahead of the host clock. |

The 120-second window is a local installation check. The Zabbix stale-data alert has its own threshold. For a custom or legacy layout use [manual verification](README.md#verify-collection).

## 4. Connect Zabbix

1. On the computer where you open Zabbix, [download the YAML](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/download/v1.3.1/template_jboss_standalone.yaml). If the v1.2.1 or v1.3.0 template is already imported, skip to point 3. For older templates follow the [upgrade guide](README.md#upgrade).
2. In **Data collection → Templates → Import**, choose the YAML. For the first import enable **Create new**, leave **Delete missing** off and review the preview before importing.
3. In **Data collection → Hosts**, open the monitored host. Link **JBoss AS 7 standalone by Zabbix agent** if needed. Keep your existing templates.
4. Open **Macros → Inherited and host macros**. Compare the **effective** values with the table. Use **Change** only for values that need an override on this host. Save with **Update**. Do not edit the shared template for a single server.

| Macro | What to do |
| --- | --- |
| `{$JBOSS.PROC.USER}` | Match the Linux username printed after `JBoss user`. The inherited value is `appserver`. For a JVM running as `demoapp`, enter just `demoapp`. |
| `{$JBOSS.SNAPSHOT}` | Keep `/run/zabbix-jboss/snapshot.json` for a standard new installation. Override only for a different writer path. |
| `{$JBOSS.DS.MATCHES}` | Keep `.*` to discover all eligible standard pools, including future ones. |
| `{$JBOSS.DS.NOT_MATCHES}` | Keep `^$` for no exclusions of nonempty names. |
| `{$JBOSS.DS.REQUIRED}` | Keep `*` unless one named pool must always be readable. This disables only that missing-pool check. |
| `{$JBOSS.ALERTS.ENABLED}` | For a quiet initial validation use `0` temporarily. After step 5 restore the original value, normally `1`. |

**Do not copy the entire terminal line into the value field.** The installer prints suggestions and never changes Zabbix. A host filter affects discovery. The collector still sends the pools it can read in the snapshot.

### Example with two pools

Suppose the CLI reports `Orders` and `Search`. These are examples only.

| Goal | DS.MATCHES | DS.REQUIRED |
| --- | --- | --- |
| Discover all present and future pools | `.*` | `*` |
| Discover all pools and alert if Orders disappears | `.*` | `Orders` |
| Discover only Orders and require it | `^Orders$` | `Orders` |

The first column of values is a regular expression. The second accepts one exact, case-sensitive name or the special value `*`. Use the management resource name from the preflight. Escape regular expression characters in the include filter, e.g. `^Orders\.EU# Monitor your first JBoss AS 7 standalone server

[Release v1.3.1](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/tag/v1.3.1) · [Full reference](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/README.md) · [Alert rules](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/ALERTS.md)

**Start with all standard pools.** In a typical installation you only need to match the process user in Zabbix. A required pool is an optional alerting decision. You can make it later.

## 1. Check that this setup fits

| Where | What you need |
| --- | --- |
| JBoss host | Linux with systemd, Bash, `ss`, Python 3.9+ at `/usr/bin/python3`, a compatible JDK and root access for setup |
| JBoss | One running standalone AS 7 JVM under a non-root account, local CLI authentication and at least one standard datasource with readable pool counters |
| Zabbix | Zabbix 8.0, a running agent or Agent 2 under a separate non-root account, and a host whose passive agent checks already work |
| Download | `curl`, `mktemp` and `sha256sum` for the download steps below |

The collector was exercised on Debian with AS 7.1.1.Final, a PostgreSQL datasource and Zabbix Agent 2. Multiple pools were tested with synthetic data. This walkthrough requires passive agent checks. Domain mode, XA-only deployments and multiple standalone JVMs are outside its scope. Other JBoss EAP or WildFly versions need separate validation. The collector considers up to 32 eligible pool names. See [scope](https://github.com/FurkanAlev/zabbix-jboss-standalone/blob/v1.3.1/README.md#scope) for name restrictions.

**Already have a collector?** If a working timer already writes a compatible snapshot, keep it and skip to step 4. Check its actual path. The YAML is unchanged from v1.2.1 and v1.3.0. Running only `--check` on a previous release counts as a new installation.

**Template already linked on a new host?** Open **Data collection → Hosts → your host → Macros → Inherited and host macros**. Record the effective `{$JBOSS.ALERTS.ENABLED}` value and whether it was inherited. For a quiet setup use **Change** to set it to `0` on this host and click **Update**. This suppresses template alarms. Restore it in step 5 or if you abandon setup.

## 2. Download and check on the JBoss host

Use a root Bash shell. This block downloads the complete ZIP into a new private directory, verifies it and extracts it. Keep the same shell open. The separate YAML download is for the Zabbix web interface.

```bash
work=$(mktemp -d /root/zabbix-jboss.XXXXXXXX) &&
cd "$work" &&
base=https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/download/v1.3.1 &&
pkg=zabbix-jboss-standalone-v1.3.1-MIT.zip &&
curl -fL --retry 3 -o "$pkg" "$base/$pkg" &&
curl -fL --retry 3 -o "$pkg.sha256" "$base/$pkg.sha256" &&
sha256sum -c "$pkg.sha256" &&
/usr/bin/python3 -I -m zipfile -e "$pkg" . &&
cd zabbix-jboss-standalone &&
sha256sum -c SHA256SUMS
```

Expect `OK` for the ZIP and every file. Stop on any failure. Review the scripts, then run the offline tests and preflight.

```bash
/usr/bin/python3 -B -m unittest discover -s tests &&
bash install.sh --check
```

Look for the test summary `OK`. Some tests simulate a CLI failure. Look for `CHECK OK` and confirm the application user, native port and expected pool names. The check reads live counters without installing a service. If the check suggests `--verify`, an installation already exists. Skip the install command and run the verification in step 3. If the check stops, see [troubleshooting](#if-you-get-stuck).

Read the three sections of the report before proceeding.

| Section | How to use it in step 4 |
| --- | --- |
| REQUIRED HOST OVERRIDES | Compare with effective values. For a stock installation with a different JVM user, the only required change is the process user. |
| KEEP TEMPLATE DEFAULTS | Leave these inherited unless you have a specific reason to override them. Check for old host overrides. |
| OPTIONAL ALERT SETTINGS | The names are choices. Keep the required-pool check off unless a particular datasource must exist. |

Keep host-specific output private. The installer cannot read or change your Zabbix host settings.

## 3. Install and verify locally

For a new installation only, run the block below. Repeat any `MANAGEMENT_PORT` or `COLLECT_JDBC` overrides used during the check with `--install`.

```bash
bash install.sh --install &&
systemctl is-active zabbix-jboss.timer &&
systemctl list-timers zabbix-jboss.timer --no-pager
```

Expect `SETUP OK` and an active timer. The one-shot service can show `inactive (dead)` between successful runs. The timer runs about once a minute. Installation does not restart the JVM or agent. Check the installed standard layout from the same extracted directory.

```bash
bash install.sh --verify
```

This read-only check inspects the installed files, timer, service result and running identities. It reads the existing snapshot as the agent account and checks JVM and JDBC data without launching the CLI or writing a new snapshot.

| Local status | Meaning |
| --- | --- |
| HEALTHY (exit 0) | Continue to step 4. Server or proxy delivery still needs confirmation in step 5. |
| WARNING (exit 2) | Review the reported capacity or optional counters before relying on them. |
| FAILED (exit 1) | Resolve the reported failure and repeat verification. A snapshot must be less than 120 seconds old and no more than 5 seconds ahead of the host clock. |

The 120-second window is a local installation check. The Zabbix stale-data alert has its own threshold. For a custom or legacy layout use [manual verification](README.md#verify-collection).

## 4. Connect Zabbix

1. On the computer where you open Zabbix, [download the YAML](https://github.com/FurkanAlev/zabbix-jboss-standalone/releases/download/v1.3.1/template_jboss_standalone.yaml). If the v1.2.1 or v1.3.0 template is already imported, skip to point 3. For older templates follow the [upgrade guide](README.md#upgrade).
2. In **Data collection → Templates → Import**, choose the YAML. For the first import enable **Create new**, leave **Delete missing** off and review the preview before importing.
3. In **Data collection → Hosts**, open the monitored host. Link **JBoss AS 7 standalone by Zabbix agent** if needed. Keep your existing templates.
4. Open **Macros → Inherited and host macros**. Compare the **effective** values with the table. Use **Change** only for values that need an override on this host. Save with **Update**. Do not edit the shared template for a single server.

| Macro | What to do |
| --- | --- |
| `{$JBOSS.PROC.USER}` | Match the Linux username printed after `JBoss user`. The inherited value is `appserver`. For a JVM running as `demoapp`, enter just `demoapp`. |
| `{$JBOSS.SNAPSHOT}` | Keep `/run/zabbix-jboss/snapshot.json` for a standard new installation. Override only for a different writer path. |
| `{$JBOSS.DS.MATCHES}` | Keep `.*` to discover all eligible standard pools, including future ones. |
| `{$JBOSS.DS.NOT_MATCHES}` | Keep `^$` for no exclusions of nonempty names. |
| `{$JBOSS.DS.REQUIRED}` | Keep `*` unless one named pool must always be readable. This disables only that missing-pool check. |
| `{$JBOSS.ALERTS.ENABLED}` | For a quiet initial validation use `0` temporarily. After step 5 restore the original value, normally `1`. |

**Do not copy the entire terminal line into the value field.** The installer prints suggestions and never changes Zabbix. A host filter affects discovery. The collector still sends the pools it can read in the snapshot.

### Example with two pools

Suppose the CLI reports `Orders` and `Search`. These are examples only.

| Goal | DS.MATCHES | DS.REQUIRED |
| --- | --- | --- |
| Discover all present and future pools | `.*` | `*` |
| Discover all pools and alert if Orders disappears | `.*` | `Orders` |
| Discover only Orders and require it | `^Orders$` | `Orders` |

The first column of values is a regular expression. The second accepts one exact, case-sensitive name or the special value `*`.  for `Orders.EU`. The required-pool check works independently of the discovery filters. Seeing a single pool is not enough reason to make it mandatory.

## 5. Prove that monitoring works

Wait for at least two fresh collector cycles. In **Monitoring → Latest data**, filter by the host and check the following.

| Item | Expected result |
| --- | --- |
| JBoss: Snapshot time | Advances between samples. The master snapshot keeps no history. |
| JBoss: Java process count | Exactly 1 |
| JBoss: Server state | `running` |
| JBoss: Skipped datasources | 0 |
| JDBC &lt;pool&gt;: AvailableCount | A recent number for each expected pool. Zero means no available capacity. |
| JDBC &lt;pool&gt;: Capacity estimate valid | 1 before relying on estimated utilization. A value of 0 means the estimate is unavailable. |

Open **JBoss standalone pools and JVM** in the host dashboards. Confirm the expected pool names under **JDBC Connection Pools**. Rate charts need at least two samples. Pool counters alone cannot prove a successful SQL transaction or application response.

**Finish by restoring the previous alert setting on this host.** If previously inherited, remove the temporary macro override and confirm the effective value (normally `1`). Otherwise restore the previous host value. Click **Update**. Check **Monitoring → Problems** after new data arrives. Notification delivery depends on your Zabbix actions.

## If you get stuck

| Symptom | First check |
| --- | --- |
| `install.sh: No such file or directory` | Run `pwd` and `ls`. Use the extracted v1.3.1 project root containing both `install.sh` and `setup/`. |
| Wrong management port | Verify the native listener and local authentication. For a known custom port, use e.g. `MANAGEMENT_PORT=10099 bash install.sh --check`. Repeat that override with `--install`. |
| Optional counter read fails | If only JDBC cache statistics are unsupported, retry with `COLLECT_JDBC=0` on both commands. Core pool statistics must still work. |
| Collector works locally but there is no fresh Zabbix data | Check the host agent interface, passive checks, effective snapshot path, and the master item's error. Inspect `journalctl -u zabbix-jboss.service -n 12 --no-pager`. |
| JVM metrics work but no JDBC items appear | Compare the readable pool names, discovery rule status, include and exclude filters. Check that the resource is a standard datasource. |
| A legacy timer or multiple JVMs are detected | Stop setup and inspect the layout. Never install a second writer for the same file. |

When reporting a problem, use synthetic examples and omit host exports, real snapshots and credentials.
