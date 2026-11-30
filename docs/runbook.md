# Runbook

Operating DrukRescue on the Kind cluster. Measured results are in [test-report.md](test-report.md).

## Bring-up from zero

```bash
echo "127.0.0.1 drukrescue.local" | sudo tee -a /etc/hosts      # once
make preflight      # tools, Docker memory (about 11 GB for env: demo), ports, images for this CPU
make kind-up        # Kind (3 nodes) + ingress-nginx + secrets + ArgoCD + root app. Prints the admin passwords once.
make kind-load      # only if preflight said the images aren't on GHCR for this CPU
make demo-check     # repeat until everything is ok (the first time, downloading images takes 15 min or more)
export ADMIN_EMAIL=admin@drukrescue.bt
export ADMIN_PASSWORD=$(kubectl -n drukrescue get secret drukrescue-bootstrap-admin -o jsonpath='{.data.password}' | base64 -d)
make seed BASE=http://drukrescue.local
```

The cluster survives a Docker or laptop restart; give it a few minutes and run `make demo-check` again.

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
| Requests freeze for 10 s or more, kindnet logs `failed to set verdict` | kindnet is throttled | re-run the `kindnet resources` lines of `scripts/bootstrap-kind.sh` |
| Everything slow, probes failing everywhere | Docker is out of memory and swaps | give it more memory, or `env: dev` |
| `make up`: `password authentication failed` | old `drukrescue_pgdata` volume, new `.env` | `docker compose down -v` (deletes the local data) |
| `429 Too many requests` on login | 10 logins/min per IP, or 5 wrong passwords | wait a minute (15 min for a locked account) |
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

| Measurement | Result |
|---|---|
| Pod deleted → replacement Ready (avg of 3) | 2.9 s (incident), 3.4 s (gateway) |
| Failed requests during a rollout and a rollback (k6, 5 req/s) | 0 of 552 |

## Proving the NetworkPolicies (A2)

Kind's network plugin (kindnet) enforces them. A timeout alone could also be broken DNS, so compare the same pod with and
without the gateway's label:

```bash
T='curl -s -o /dev/null -m 4 -w "HTTP %{http_code}\n" http://incident:8000/healthz; echo "curl exit $?"'
kubectl -n drukrescue run nc-plain --rm -i --restart=Never --image=curlimages/curl:8.11.1 --command -- sh -c "$T"
#   HTTP 000, curl exit 28   (timed out: packets dropped)
kubectl -n drukrescue run nc-gw --rm -i --restart=Never --image=curlimages/curl:8.11.1 \
  --labels=app.kubernetes.io/name=gateway,app.kubernetes.io/part-of=drukrescue --command -- sh -c "sleep 3; $T"
#   HTTP 200, curl exit 0    (same pod, allowed label)
kubectl -n drukrescue exec deploy/dispatch -- python -c "import urllib.request as u;print(u.urlopen('http://incident:8000/healthz',timeout=4).status)"
#   200                      (Dispatch is on Incident's list)
kubectl -n drukrescue exec deploy/weather -- python -c "import urllib.request as u;print(u.urlopen('http://incident:8000/healthz',timeout=4).status)"
#   URLError                 (Weather is not)
```

## Rotating the JWT secret (A4)

See [security.md](security.md#rotating-the-jwt-secret). Everyone is logged out.

## Backup and restore of PostgreSQL

```bash
kubectl -n data exec postgres-0 -- pg_dump -U postgres -d drukrescue -Fc > drukrescue.dump
kubectl -n data exec -i postgres-0 -- pg_restore -U postgres -d drukrescue --clean --if-exists --single-transaction < drukrescue.dump
```

The restore is one transaction: it works completely or changes nothing. Keep the dump out of Git (it holds personal data).

## What a RabbitMQ restart does

Queues are durable and messages persistent, so waiting messages survive. Meanwhile reports are still saved in PostgreSQL;
services reconnect by themselves. Incidents that could not be queued stay `VERIFIED`: `POST /api/incidents/{id}/redispatch`.
