# Runbook

Operating DrukRescue on the Kind cluster. Sections marked **TODO** are filled in during week 7 (see TASKS.md).

## Bring-up from zero

```bash
make kind-up        # Kind (3 nodes) + ingress-nginx + secrets + ArgoCD + root app. Prints the admin passwords once.
make kind-load      # only if CI hasn't pushed images to GHCR yet
echo "127.0.0.1 drukrescue.local" | sudo tee -a /etc/hosts
make seed BASE=http://drukrescue.local
```

## Where to look

| What | Command |
|---|---|
| ArgoCD UI | `kubectl -n argocd port-forward svc/argocd-server 8081:80` → http://localhost:8081 |
| Grafana | `kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80` → http://localhost:3000 |
| RabbitMQ UI | `kubectl -n data port-forward svc/rabbitmq 15672` → http://localhost:15672 |
| All app pods | `kubectl -n drukrescue get pods -o wide` |
| A service's logs | `kubectl -n drukrescue logs deploy/dispatch -f` (or Loki in Grafana: `{app="dispatch"}`) |
| Dispatch autoscaler | `kubectl -n drukrescue get hpa dispatch -w` |
| Readiness of one service | `kubectl -n drukrescue exec deploy/gateway -- python -c "import urllib.request as u;print(u.urlopen('http://incident:8000/readyz').read())"` |

## Common problems

| Symptom | Likely cause | Fix |
|---|---|---|
| Pods `ImagePullBackOff` | images not in GHCR yet / package is private | `make kind-load`, or make the GHCR packages public |
| Service `0/1 Ready`, `/readyz` says `database: failing` | Postgres not ready, or secret missing | `kubectl -n data get pods`; re-run `scripts/create-secrets.sh` |
| `password authentication failed for user svc_x` | secrets regenerated after Postgres was initialised | delete the Postgres PVC (`kubectl -n data delete pvc data-postgres-0`) and let it re-init, **or** restore the old secret |
| Incidents stuck in `VERIFIED` | no free units, or Dispatch down | check `dispatch` logs; free units by resolving incidents; `POST /api/incidents/{id}/redispatch` |
| HPA shows `<unknown>` for the external metric | adapter can't find the series | see TASKS.md C2; check `rabbitmq_queue_messages_ready{queue="dispatch.requests"}` in Prometheus |
| Messages in `drukrescue.dead-letter` | a consumer failed twice | read the consumer's logs around that time (search `handler failed`) |

## Rollback

```bash
git log --oneline -- deploy/charts/<service>/values.yaml   # find the bump commit
git revert <sha> && git push                               # ArgoCD rolls back
```

## Load test and autoscaling (C1/C2)

```bash
# 0. demo env (2 replicas, Dispatch HPA 2-6, PROCESSING_DELAY_SECONDS=2.5): env: demo in deploy/argocd/apps/values.yaml
# 1. the external metric must answer (value = messages waiting in dispatch.requests):
kubectl get --raw "/apis/external.metrics.k8s.io/v1beta1/namespaces/drukrescue/rabbitmq_queue_messages_ready?labelSelector=queue%3Ddispatch.requests"
kubectl -n drukrescue get hpa dispatch          # TARGETS must show a number, not <unknown>
# 2. enough units so every report can be assigned (100 "Load Team NNN" + 100 "LT-NNN" vehicles, ~4 min, once):
python3 loadtest/units.py add --base http://drukrescue.local
# 3. watch (second terminal):  kubectl -n drukrescue get hpa dispatch -w
# 4. burst: 100 reports in < 60 s, each verified by the admin
k6 run -e BASE_URL=http://drukrescue.local -e CITIZEN_EMAIL=citizen@drukrescue.bt -e CITIZEN_PASSWORD=... \
       -e ADMIN_EMAIL=... -e ADMIN_PASSWORD=... loadtest/burst.js
# 5. afterwards: cancel the load-test incidents (frees the units), optionally delete the units
python3 loadtest/units.py cleanup --base http://drukrescue.local
python3 loadtest/units.py remove  --base http://drukrescue.local
```

How to read it:

- **k6 summary** (also in `loadtest/results/burst-*.txt`): `incidents_reported` = 100, `http_req_failed` 0 %,
  `time_to_dispatch` p95 = reported → DISPATCHED, `incidents_not_dispatched` = reports that were still waiting
  when teardown gave up (`WAIT_SECONDS`, default 180).
- **Grafana:** the queue depth (`rabbitmq_queue_messages_ready{queue="dispatch.requests"}`) climbs to ~100, the HPA desired
  replicas go 2 → 6 within ~30 s (HPA sync 15 s + Prometheus scrape interval), the queue drains at ~6 × 1/2.5 s ≈ 2.4 messages/s,
  and after the 120 s scale-down stabilisation window replicas return to 2.
- Without `units.py add` only 8 teams exist: ~90 reports end as `dispatch.unassigned` after 3 attempts. Scaling still shows,
  but `incidents_not_dispatched` will be ~90. Say so if you demo it that way.

## Self-healing and zero-downtime (C4)

```bash
scripts/selfheal.sh incident 3          # delete a pod 3x, time until a replacement is Ready (target < 30 s)
CITIZEN_EMAIL=... CITIZEN_PASSWORD=... scripts/zero-downtime.sh incident               # k6 5 req/s + rollout restart
CITIZEN_EMAIL=... CITIZEN_PASSWORD=... MODE=gitops scripts/zero-downtime.sh incident   # k6 only; push the tag change in Git
```

Output is saved in `loadtest/results/` (`selfheal-*.txt`, `steady-*.txt`). Why it works: `maxUnavailable: 0` / `maxSurge: 1`
(a new pod must be Ready before an old one stops), readiness probe on `/readyz`, a 5 s `preStop` sleep so the Service drops
the pod before it stops accepting connections, and PDBs + 2 replicas in the demo env.

| Measurement | Result (fill in from loadtest/results/) |
|---|---|
| Pod deleted → replacement Ready (avg of 3) | _… s_ |
| Failed requests during rolling update (k6, 5 req/s) | _0 of …_ |

## TODO (week 7)

- [ ] NetworkPolicy verification commands and expected output (A2)
- [ ] Secret rotation procedure (A4)
- [x] Load test procedure + how to read the dashboard (C1/C2)
- [x] Pod-kill and rolling-update procedures (C4); fill in the measured numbers above
- [ ] Backup/restore of PostgreSQL (`pg_dump` from the pod) and what happens to RabbitMQ messages on restart
