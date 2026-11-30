# Slide notes: final presentation

How to turn the proposal deck into the final deck. Keep the old deck's look: same template, colours, fonts, logos, footer
and slide numbers. Change the header text from "Project Proposal" to "Final Presentation".

## Rules

- **About 90 % what we built and measured, 10 % what comes next.** Future work is one slide, slide 13, and nowhere else.
- Past tense and results, not plans: "Dispatch scaled 2 → 6", not "will scale".
- Use only the numbers in this file. They come from [test-report.md](test-report.md). Don't round, add or estimate.
- Few words per slide. Diagrams and big numbers over bullet lists.
- The pictures are real screenshots in [docs/images](images). Use them as they are: crop if needed, never redraw or edit them.
- 15 slides, about 10 minutes plus the live demo.

## Slides

**1. Title.** Same as the old slide 1, with "Final Presentation".

**2. The problem.** Keep old slide 2. Shorten it.

**3. Aim and objectives.** Old slide 3 with a tick on each:

| | Objective | Result |
|---|---|---|
| a | Helm charts | one library chart, 16 charts, 2 environments |
| b | GitOps with ArgoCD | 24 applications, all Synced and Healthy |
| c | Observability | one metric followed to a trace across 9 services, and to its logs |
| d | Autoscaling on queue depth | Dispatch 2 → 6 → 2 |
| e | Dashboards | Command Centre and Cluster Health, stored in Git |

**4. One platform, three users.** Old slide 4, updated to what the app does:
- Citizen: report with location, track status live, receive alerts, find the nearest shelters
- Responder: accept or reject assignments, share location and status, update progress
- Command Centre: verify incidents, see teams and vehicles, send area alerts, view analytics
- Keep the lifecycle arrows. Picture: [command-centre.png](images/command-centre.png)
  (optional, small: [citizen.png](images/citizen.png) and [responder.png](images/responder.png))

**5. 15 independent microservices.** Old slide 5. Change Notification to "In-app messages". Keep the five
"what makes it independent" cards, with "Own scaling: own replicas and probes; autoscaling on Dispatch".

**6. System architecture.** Old slide 6 with three edits: Promtail → **Grafana Alloy**; Redis "cache, sessions" →
**"cache, rate limits"**; add "Trivy scan" under Delivery.

**7. How a report becomes a rescue.** New, as a flow diagram:
Citizen reports → Gateway checks the login → Incident saves it → Admin verifies → RabbitMQ queue → Dispatch picks the
nearest free team and vehicle → citizen and responder are notified → responder resolves it → units are free again.

**8. Kubernetes and Helm.** Old slide 7. Change "entry point, TLS" to "entry point". Under "Every service chart renders"
keep Deployment, Service, ConfigMap, Secret ref, NetworkPolicy and ServiceMonitor, and add "PDB and HPA where enabled".

**9. GitOps with ArgoCD.** Old slide 8 pipeline (one repository, with a `deploy/` folder that ArgoCD watches), plus results:
- New version rolled out 7 s after ArgoCD saw the change, `git revert` rolled it back in 6 s
- 0 of 552 requests failed during both
- Manual change to the cluster reverted in about 2 s
- Broken image: rollout stalled, old pods answered 25 of 25 requests

Picture (small): [argocd.png](images/argocd.png)

**10. Autoscaling (the headline).** Old slide 10 with the real settings, `averageValue: "10"` and "100 reports in one burst".
Picture: [autoscaling.png](images/autoscaling.png). Next to it, a line chart from this data (the picture peaks at 88 instead of 96
because Grafana samples every 15 s, so don't print a peak number on it):

| Seconds | 0 | 8 | 15 | 22 | 26 | 30 | 37 | 45 | 52 | 59 | 63 | 162 | 176 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Messages waiting | 0 | 96 | 92 | 86 | 78 | 72 | 54 | 36 | 22 | 6 | 0 | 0 | 0 |
| Desired Dispatch pods | 2 | 2 | 2 | 2 | 6 | 6 | 6 | 6 | 6 | 6 | 6 | 4 | 2 |

Keep the "Why not CPU?" line.

**11. Dashboards and observability.** Old slide 9, shortened. Pictures: [grafana-command-centre.png](images/grafana-command-centre.png), [cluster-health.png](images/cluster-health.png)
and [trace.png](images/trace.png).
Caption: 46 of 46 targets up, 14 alert rules.

**12. Results.** Old slide 13 as four big numbers, "target → measured":

| Target | Measured |
|---|---|
| Dispatch 2 → 6 | **2 → 6 → 2** |
| 0 downtime | **0 of 552** requests failed |
| < 30 s to replace a killed pod | **about 3 s** |
| 100 reports | **100 of 100** dispatched, 0 failed requests |

Small footer: "Measured on one laptop, 3-node Kind cluster, 30 Nov 2026."

**13. What comes next (the 10 %).** One slide, four short points:
- Command Centre screens for supplies, weather and manual dispatch (the APIs are done)
- Supply requests from the field, and photos with reports
- SMS and email delivery
- TLS, and more replicas on a bigger cluster

Footer: "Known limit: Kind runs on one host. Production would use several, with a replicated PostgreSQL."

**14. Live demo.** One line each: report → verify and dispatch → alert → resolve → trace → 100-report burst → kill a pod →
new version through Git → rollback.

**15. Thank you.** Same as the old last slide.

## Leave out

The old slides 11 (capacity estimate), 12 (feasibility) and 14 (work plan): they were about planning.
