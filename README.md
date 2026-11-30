# DrukRescue

**A Kubernetes-based emergency & disaster response platform for Bhutan.**
Citizens report incidents, the system dispatches the nearest available team, and everyone sees live status.

15 Python (FastAPI) microservices on Kubernetes, packaged with **Helm** (one shared library chart), delivered by
**ArgoCD (GitOps)**, observed with **Prometheus / Grafana / Loki / Tempo**. The Dispatch service **autoscales 2 → 6
pods on RabbitMQ queue depth** during a disaster surge.

College of Science and Technology, Royal University of Bhutan.
Team: Dupchu Wangmo · Kinley Palden · Kelden Phuntsho Dorji · Tshering Wangpo Dorji

> 📋 The plan is in [`rescue.md`](rescue.md). Who does what is in [`TASKS.md`](TASKS.md). How we work is in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Status

| Area | State |
|---|---|
| 15 microservices + shared template (`libs/common`) | ✅ implemented, unit tested |
| Web app: citizen, responder and Command Centre views | ✅ |
| Helm library chart + 16 charts, dev/demo envs | ✅ |
| GitOps: ArgoCD app-of-apps, rollout and `git revert` rollback | ✅ rehearsed on Kind |
| Autoscaling: Dispatch 2 → 6 on RabbitMQ queue depth | ✅ measured |
| Observability: Prometheus, Tempo, Loki, Grafana, 2 dashboards, 14 alert rules | ✅ |
| CI: lint, test, build for Intel + Apple Silicon, image scan, tag bump | ✅ |

Measured results: [`docs/test-report.md`](docs/test-report.md). What comes next: [`TASKS.md`](TASKS.md#next-after-the-presentation).

## Screenshots

| Command Centre | Responder |
|---|---|
| ![Command Centre: incidents, teams and area alerts](docs/images/command-centre.png) | ![Responder: assignment with accept, en route and on scene](docs/images/responder.png) |

| A citizen follows a report live | 100 reports at once: Dispatch scales 2 → 6 → 2 on queue depth |
|---|---|
| ![Citizen: report progress from reported to resolved](docs/images/citizen.png) | ![Grafana: messages waiting and Dispatch replicas over time](docs/images/autoscaling.png) |

| One request traced across 9 services (Tempo) | Cluster Health (Grafana) |
|---|---|
| ![Tempo trace from the gateway through incident, audit, analytics and notification](docs/images/trace.png) | ![Cluster Health dashboard](docs/images/cluster-health.png) |

| Command Centre dashboard during the burst (Grafana) | GitOps: 24 applications, all Synced and Healthy (ArgoCD) |
|---|---|
| ![Command Centre dashboard](docs/images/grafana-command-centre.png) | ![ArgoCD applications](docs/images/argocd.png) |

## Quick start (laptop, no Kubernetes)

Needs Docker and Python 3.12+.

```bash
make env     # creates .env with random secrets and prints the admin login
make up      # builds and starts all 15 services + Postgres, RabbitMQ, Redis, frontend
make seed    # demo responders, vehicles and logins (passwords printed once)
make smoke   # end-to-end check: report → verify → dispatch → notify → resolve → units freed
```

- App: http://localhost:8080 · API: http://localhost:8000/api · RabbitMQ UI: http://localhost:15672
- Traces/logs/metrics locally: set `OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4318` in `.env`, then
  `docker compose --profile obs up -d` and open Grafana at http://localhost:3000

Try the flow with curl:

```bash
TOKEN=$(curl -s localhost:8000/api/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"citizen@drukrescue.bt","password":"<printed by make seed>"}' | jq -r .access_token)
curl -s localhost:8000/api/incidents -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"type":"FLOOD","severity":"HIGH","description":"Flooding near Babesa","lat":27.4447,"lng":89.6476,"district":"Thimphu","location_name":"Babesa"}'
# then, as admin: POST /api/incidents/INC-2026-001/verify  → Dispatch assigns the nearest team within seconds
```

## On Kubernetes (Kind + ArgoCD)

Needs about 11 GB of memory for Docker (Docker Desktop > Settings > Resources) and some patience the first time: several
GB of images are downloaded, so don't do this for the first time right before a demo. On Windows, run it inside WSL2.
A smaller laptop can use the docker-compose route above, or `env: dev` in `deploy/argocd/apps/values.yaml`.

```bash
make preflight    # can this laptop run it? (tools, memory, ports, hosts file)
make kind-up      # 3-node Kind, ingress-nginx, secrets, ArgoCD, root app-of-apps; prints the passwords once
make kind-load    # only if the images aren't on GHCR for your CPU (preflight tells you): builds them here
make demo-check   # everything green? then: make seed BASE=http://drukrescue.local
```

After that, **Git is the only way to change the cluster**: edit `deploy/`, push, and ArgoCD syncs.
Details and troubleshooting are in [`docs/runbook.md`](docs/runbook.md).

## Repository layout

```
libs/common/            drukcommon: the shared service template (health, metrics, tracing, logs, DB, events, auth)
services/<name>/        one folder per microservice: app/, tests/, requirements.txt
services/_template/     copy this to add a new service
frontend/               static web app (nginx)
deploy/charts/          Helm: drukrescue-lib (library), one chart per service, platform, observability
deploy/envs/            dev and demo values
deploy/argocd/          root app + app-of-apps
deploy/observability/   values for kube-prometheus-stack, Loki, Tempo, Alloy, prometheus-adapter
deploy/kind/            Kind cluster config
scripts/                bootstrap, secrets, seed, .env generator, demo checks, C4 evidence, branch protection
loadtest/               k6 burst and steady tests
docs/                   architecture, event contracts, runbook, security, test report, slide notes
```

## Common commands

`make help` lists everything. The ones you'll use most:

| Command | What it does |
|---|---|
| `make test` / `make test-incident` | unit tests (all / one service) |
| `make lint` | ruff |
| `make helm-template ENV=demo` | objective (a): render all services from the library chart |
| `make up` / `make down` / `make logs` | local stack |
| `make preflight` / `make demo-check` | is the laptop / the running cluster ready? |
| `make kind-up` / `make kind-load` / `make kind-down` | cluster |

## Docs

- [Architecture](docs/architecture.md): services, request flow, failure handling, security, GitOps, observability
- [Event contracts](docs/events.md): every RabbitMQ message and who consumes it
- [Runbook](docs/runbook.md): operating and debugging the cluster
- [Security](docs/security.md): threat model, controls, known limits
- [Test report](docs/test-report.md): unit tests, load test, autoscaling, self-healing, GitOps
- [Slide notes](docs/presentation.md): what to put on the final presentation slides
