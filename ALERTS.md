# Trigger behavior and upgrade guide · 1.2.1

The template carries nine host triggers and four trigger prototypes per discovered standard pool. The trigger names, severities, item keys and UUIDs are retained. Two utilization prototypes now reference two items in one discovery rule and are stored at rule level. Version 1.2.1 retains the collection path and all 1.1.0 trigger definitions. See the README for the dashboard upgrade from 1.1.0 or 1.2.0.

## Upgrade from 1.0.0

1. Export the deployed template as a private rollback copy. Check for local edits, open problems and notification actions. A template update affects every host that inherits it.
2. In **Data collection → Templates → Import**, select the new YAML. For an existing complete installation use **Update existing**, including triggers and discovery rules. Leave **Create new** and **Delete missing** off. Review the changes before committing. Stop on unexpected replacements, deletes, or duplicate prototypes. Keep the existing host link.
3. Confirm the host macro overrides, including ALERTS.ENABLED. A value of 1 enables these conditions. Changing it to 0 makes the trigger expressions false on reevaluation and may resolve open problems. It is not a notification mute. Use normal maintenance procedures or an isolated test host when appropriate.
4. Check the discovery rule after a few fresh samples. Verify four trigger prototypes, nine host triggers, no duplicate names per pool, the dependency list, and the recovery conditions. Verify current snapshot timestamps, process count, server state, availability, percentage and validity. Review unsupported items and unknown trigger states. Notification delivery depends on local actions and recipients.
5. To roll back, import the private export with Update existing enabled. Review the preview. Do not unlink and clear the template. No Linux changes are needed.

## Decision table

The model assumes one new snapshot per minute. Polling the same unchanged file twice does not create a second snapshot. Two recent measurements means two values in four minutes. Sample windows tolerate jitter. They do not guarantee that an exact duration has elapsed.

| Condition | Opens | Resolves |
|---|---|---|
| Java process absent | Two recent zero counts | Two recent positive counts |
| Missing or stale snapshot | No new sample in the stale window or timestamp offset beyond the limit, default 4 minutes | New, timely data |
| Server outside running state | Two recent zero running flags | Two recent running flags |
| JVM restart | Uptime decreases | Next non-decreasing measurement |
| Some pools skipped | Two recent positive counts | Two recent zero counts |
| Optional metrics unavailable | Two recent incomplete flags with the optional check enabled | Two recent complete flags or optional check disabled |
| Required pool unreadable | Exact required name absent from both recent lists | Exact name on both recent lists |
| Heap or class memory | Last ten values at or above the configured limit within 12 minutes | Two recent values strictly below the limit minus 5 percentage points |
| No available capacity | Two recent zeros in AvailableCount | Two recent positive values |
| Capacity estimate unavailable | Two recent invalid flags | Two recent valid flags |
| Pool warning | Last five values at or above Warning within 7 minutes, two of the latest three below High within 5 minutes and two recent positive availability readings | Two recent readings strictly below Warning minus 5 points, or escalation to High or exhaustion |
| Pool High | Last three values at or above High within 5 minutes and two recent positive availability readings | At least two of the last three below High within 5 minutes or confirmed exhaustion |

Use thresholds greater than 5 and at most 100, with Warning below High. Defaults give a pool warning at 80% and clear it below 75%. High starts at 95%. Heap starts at 85% and clears below 80%. Class memory starts at 90% and clears below 85%. The five-point margin applies to pool Warning and memory. Pool High uses two of three samples for recovery. A lower tier can open when a higher tier resolves. This may produce separate recovery and escalation notifications.

## Dependencies

- The process trigger is the parent of snapshot freshness. Snapshot freshness is the parent of server state.
- Server state is the parent of heap, class memory, required pool, available capacity and estimate validity.
- Required pool is the parent of skipped pools. Skipped pools is the parent of optional counter completeness.
- Each pool's validity trigger is the parent of its two utilization triggers. Exhaustion can be detected from raw availability even if the estimate is invalid.
- Restart is independent. The collector cannot infer failed client requests from a TimedOut counter alone.

A dependency blocks reevaluation while its parent is in problem state. It does not retroactively close existing problems. A child can need another metric after recovery. The tests assume synchronized item updates, so separate item arrivals and server scheduling must also be checked in a lab.

## Offline and live validation

Run `python3 -B -m unittest discover -s tests -v`. The trigger tests interpret a limited subset of the exported expressions using synthetic data. They do not implement the Zabbix parser, unknown states, proxy delays, LLD lifecycle or action processing. The scenario sweep uses a fixed seed and checks 3,200 transitions for concurrent pool utilization and exhaustion events.

For a live drill use an isolated test host and synthetic values without production notifications. Do not exhaust a real pool or stop a production JVM. Check the event history for a sustained warning, escalation, zero capacity, two positive samples and two low readings. Check a missed snapshot separately. A dependency is not a general outage detector. Keep the host's own agent availability checks enabled.

[Recovery expressions](https://www.zabbix.com/documentation/8.0/en/manual/config/triggers/trigger) · [Dependencies](https://www.zabbix.com/documentation/8.0/en/manual/config/triggers/best_practices/dependencies) · [History functions](https://www.zabbix.com/documentation/8.0/en/manual/config/triggers/expression/history)
