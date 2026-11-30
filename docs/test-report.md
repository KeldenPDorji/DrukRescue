# Test report

**Setup.** Measured on 30 November 2026 on one laptop (Apple Silicon, 10 cores, 16 GB; Docker given 11 GB): 3-node Kind
cluster (Kubernetes 1.36), `env: demo`, all 24 ArgoCD applications Synced and Healthy, full observability stack running.
ArgoCD synced from a local Git server holding this repository, with images built on the same laptop. CI and GHCR were
not part of these measurements.

## Summary

| Target (proposal) | Result | |
|---|---|---|
| Dispatch scales 2 → 6 on queue depth | 2 → 6 → 2 | ✅ |
| 0 downtime during a rolling update | 0 of 552 requests failed | ✅ |
| < 30 s to replace a killed pod | 2.9 s (incident), 3.4 s (gateway) | ✅ |
| 100 incident reports | 100 of 100 accepted and dispatched | ✅ |

## Unit tests and static checks

357 tests, all passing (`make test` runs every service separately); `make lint` (ruff) is clean; both environments render
all 16 charts. The concurrency tests (stock, login lockout,
analytics upserts) use real parallel connections. The tests of Resource, Weather, Analytics and the login lockout were
themselves checked by breaking the code on purpose (removing a lock, a role check, a filter) and confirming a test fails.
All 14 alert rules load in Prometheus; the platform, GitOps and supplies rules also have `promtool` behaviour tests.

## Load test and autoscaling (C1, C2)

`loadtest/burst.js`: 20 virtual users send 100 reports, an admin verifies each one. Dispatch takes 2.5 s per incident
(`PROCESSING_DELAY_SECONDS`), the HPA target is 10 waiting messages per pod.

| Metric | Result | Target |
|---|---|---|
| Reports accepted | 100/100 | 100 |
| Failed HTTP requests | 0 of 215 | < 1 % |
| Report latency p95 | 179 ms | < 1000 ms |
| Verify latency p95 | 170 ms | < 1000 ms |
| Peak queue depth (sampled every 3-4 s) | 96 | |
| Dispatch replicas | 2 → 6 → 2 | 2 → 6 → 2 |
| First backlog seen → 6 pods ready | about 22 s | |
| First backlog seen → queue empty | about 55 s | |
| Queue empty → back to 2 pods | about 113 s | about 120 s |
| Reports dispatched | 100/100 | 100 |
| Time to dispatch p50 / p95 | 36.8 s / 56.8 s | |

| Seconds | 0 | 8 | 15 | 22 | 26 | 30 | 37 | 45 | 52 | 59 | 63 | 162 | 176 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Messages waiting | 0 | 96 | 92 | 86 | 78 | 72 | 54 | 36 | 22 | 6 | 0 | 0 | 0 |
| Desired pods | 2 | 2 | 2 | 2 | 6 | 6 | 6 | 6 | 6 | 6 | 6 | 4 | 2 |

![Grafana: messages waiting and Dispatch replicas during the burst](images/autoscaling.png)

Grafana's peak is lower than the table's (88 instead of 96) because Prometheus samples every 15 s; the table was read from
RabbitMQ every 3-4 s. The "dispatch replicas" line is hidden behind "HPA desired": they had the same values.

**Discussion.** Two pods drain about 0.8 messages/s, so 100 reports would take about 125 s. With six pods the measured
rate is about 2.2 messages/s, close to the theoretical 2.4. The first 20 s are the reaction time: Prometheus scrapes
every 15 s and the HPA evaluates every 15 s.

**Repeated on the cluster deployed from GitHub** (images built by CI, same evening): 100/100 reports accepted and dispatched,
0 of 214 requests failed, 2 → 6 → 2, time to dispatch p50 / p95 34.2 s / 52.6 s, no container restarts. The Command Centre,
Cluster Health and ArgoCD pictures are from this run.

![Command Centre dashboard during the second burst](images/grafana-command-centre.png)

## Self-healing and rolling updates (C4)

| Test | Result |
|---|---|
| Delete an incident pod, 3 runs | 3.2 / 3.1 / 2.5 s until 2/2 Ready |
| Delete a gateway pod, 3 runs | 3.2 / 3.7 / 3.2 s until 2/2 Ready |
| k6 at 5 requests/s during a rollout **and** a rollback | 0 of 552 failed |

## GitOps (demo steps 9 and 10)

ArgoCD was told to refresh right after each push; without that it polls Git every few minutes.

| Test | Result |
|---|---|
| New image tag pushed to Git → rolled out | 7 s |
| `git revert` → rolled back | 6 s |
| Manual `kubectl scale` to 5 replicas | reverted to 2 in about 2 s |
| Image tag that doesn't exist | rollout stalls, old pods keep serving: 25 of 25 requests answered 200 |

## Observability

Every dashboard query returns data and all 46 scrape targets are up. One exemplar on the time-to-dispatch panel led to a
trace across 9 services, and that trace id to the matching log lines in Loki.

![One request in Tempo: 118 spans across 9 services](images/trace.png)

## Web app

The whole demo story was clicked through in a real browser (headless Chromium) as citizen, admin and responder: register,
report, verify, automatic dispatch, area alert, accept, en route, on scene, resolved. All checks passed, with no browser errors.

## Security and data

| Test | Result |
|---|---|
| Pod in `drukrescue` → any of the 15 services | dropped |
| The same pod, labelled as the gateway → incident | HTTP 200 (so the block really is the policy) |
| Pod in another namespace → services, PostgreSQL, RabbitMQ, Redis | dropped |
| `svc_resource` database user reads another service's tables | permission denied |
| 60 parallel wrong logins against two auth pods | 5 reached the password check, 55 refused |
| 40 parallel stock withdrawals of 5 from 100 | exactly 20 succeed, stock ends at 0 |
| Audit hash chain after 400 events through two pods, 3 runs | valid |
| JWT secret rotated | old token 401, new login works |
| PostgreSQL dump, delete, restore | all rows back |
| RabbitMQ restarted with 5 waiting messages | 5 still there |

The first six rows and the audit row were measured earlier the same day on a Kind cluster without ArgoCD.

## Problems found by testing, and fixed

| Problem | Effect | Fix |
|---|---|---|
| kindnet limited to 0.1 CPU | dropped packets, requests froze 10-65 s | higher limits in `bootstrap-kind.sh` |
| ingress-nginx could land on a worker node | `drukrescue.local` unreachable | pinned to the control-plane node |
| uvicorn closed idle connections before nginx did | about 1 in 350 POSTs got a 502 | `--timeout-keep-alive 75` (then 0 of 1,248) |
| FastAPI's built-in telemetry ran next to ours | every span exported twice, probes traced | switched off in `create_app` |
| Alloy streamed every pod's logs on every node | duplicate log lines, busy API server | reads its own node's log files |
| two audit pods appended at the same time | broken hash chain | database lock while appending |
| CI built Intel images only | would not start on Apple Silicon | images for both |
| incident counters had no starting value | the "by type" panel missed most of a burst | every type starts at 0 |
| responder logins belonged to teams far from Babesa | responder view empty in the demo | logins for the two nearest teams |
| volume permissions rewritten on restart | RabbitMQ did not start | `fsGroupChangePolicy: OnRootMismatch` |

**Capacity.** With 8 GB for Docker the full stack swapped and missed the 30 s target (34 s on average). With 11 GB there
was no memory or I/O pressure. To save memory the seven low-traffic services run one replica in `env: demo`.
