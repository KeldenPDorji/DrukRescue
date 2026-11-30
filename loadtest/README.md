# Load tests (TASKS.md C1, C4)

| File | What |
|---|---|
| `burst.js` | 100 reports in < 60 s, each verified as admin → Dispatch queue grows → HPA 2 → 6. Teardown waits for dispatch and records `time_to_dispatch`. |
| `units.py` | `add` 100 extra teams + vehicles so every report can be assigned; `cleanup` cancels the load-test incidents (frees units); `remove` deletes the units. |
| `steady.js` | Low constant rate (5 req/s) for the zero-downtime check; threshold: 0 failed requests. Driven by `scripts/zero-downtime.sh`. |
| `results/` | k6 summaries (`burst-*.txt/json`, `steady-*.txt`) and `scripts/selfheal.sh` output, for the test report. |

Full procedure and how to read the dashboards: [docs/runbook.md](../docs/runbook.md#load-test-and-autoscaling-c1c2).

Locally (docker-compose, no HPA) the burst still works and is a good dry run:

```bash
python3 loadtest/units.py add
k6 run -e CITIZEN_EMAIL=citizen@drukrescue.bt -e CITIZEN_PASSWORD=... -e ADMIN_EMAIL=... -e ADMIN_PASSWORD=... loadtest/burst.js
python3 loadtest/units.py cleanup
```

## Test report: load test result (template, fill in after the run on Kind)

> **Setup.** Kind, 3 nodes, `env: demo`: Dispatch 2–6 replicas (HPA on `rabbitmq_queue_messages_ready{queue="dispatch.requests"}`,
> target 10 messages/pod), `PROCESSING_DELAY_SECONDS=2.5`, 108 teams / 110 vehicles.
> **Load.** k6 `burst.js`: 20 VUs, 100 reports (+100 admin verifies) in _… s_.
>
> | Metric | Result | Target |
> |---|---|---|
> | Reports accepted | _…/100_ | 100 |
> | Failed HTTP requests | _… %_ | < 1 % |
> | Report latency p95 | _… ms_ | < 1000 ms |
> | Peak queue depth | _…_ | — |
> | Dispatch replicas | 2 → _…_ → 2 | 2 → 6 → 2 |
> | Time to scale out to 6 | _… s_ | — |
> | Reports dispatched | _…/100_ | 100 |
> | Time to dispatch p50 / p95 | _… s / … s_ | — |
>
> **Discussion.** _With 2 pods the queue drains at 0.8 msg/s (~125 s for 100); at 6 pods ≈ 2.4 msg/s. Compare the measured
> drain time with that, and note the HPA reaction delay (15 s sync + scrape interval) and the 120 s scale-down window._
