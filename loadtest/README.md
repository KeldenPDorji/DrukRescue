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

Results and discussion: [docs/test-report.md](../docs/test-report.md#load-test-and-autoscaling-c1-c2).
