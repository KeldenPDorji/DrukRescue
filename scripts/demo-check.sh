#!/usr/bin/env bash
# Two checklists for demo day. Reads only, changes nothing.
#   scripts/demo-check.sh preflight   before `make kind-up`: can this laptop run the demo?
#   scripts/demo-check.sh cluster     after it: is the cluster ready to be shown?
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()   { printf '  ok    %s\n' "$1"; }
bad()  { printf '  FAIL  %s\n        -> %s\n' "$1" "$2"; fails=$((fails + 1)); }
warn() { printf '  warn  %s\n        -> %s\n' "$1" "$2"; }
host_ok() { grep -qE '^[[:space:]]*127\.0\.0\.1[[:space:]].*drukrescue\.local' /etc/hosts; }
HOSTS_FIX='echo "127.0.0.1 drukrescue.local" | sudo tee -a /etc/hosts'

preflight() {
  for tool in docker kind kubectl helm k6 jq python3; do
    if command -v "$tool" >/dev/null; then ok "$tool installed"; else bad "$tool is missing" "install it (macOS: brew install $tool)"; fi
  done
  if ! docker info >/dev/null 2>&1; then
    bad "Docker is not running" "start Docker Desktop"
  else
    gib=$(docker info --format '{{.MemTotal}}' | awk '{printf "%.1f", $1 / 1073741824}')
    cpus=$(docker info --format '{{.NCPU}}')
    if awk "BEGIN{exit !($gib >= 7.5)}"; then ok "Docker has $gib GiB memory"
    else bad "Docker has only $gib GiB memory" "Docker Desktop > Settings > Resources: at least 8 GB, better 10 GB"; fi
    if [ "$cpus" -ge 4 ]; then ok "Docker has $cpus CPUs"; else bad "Docker has $cpus CPUs" "give it at least 4"; fi
    if kind get clusters 2>/dev/null | grep -qx drukrescue; then
      ok "Kind cluster 'drukrescue' exists already"
    else
      for port in 80 443; do
        if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then bad "port $port is in use" "stop whatever uses it (lsof -i :$port)"
        else ok "port $port is free"; fi
      done
    fi
  fi
  if host_ok; then ok "/etc/hosts has drukrescue.local"; else bad "/etc/hosts has no drukrescue.local" "$HOSTS_FIX"; fi
  arch=$(docker version --format '{{.Server.Arch}}' 2>/dev/null)
  for s in gateway dispatch frontend; do
    tag=$(sed -nE 's/^  tag: ([^ ]+).*/\1/p' "deploy/charts/$s/values.yaml" | head -1)
    if docker buildx imagetools inspect --raw "ghcr.io/keldenpdorji/drukrescue-$s:$tag" 2>/dev/null \
        | jq -e --arg a "$arch" '.manifests[]? | select(.platform.architecture == $a)' >/dev/null; then ok "image $s:$tag is available for $arch"
    else warn "image $s:$tag is not on GHCR for $arch" "after 'make kind-up' run 'make kind-load' (builds it here)"; fi
  done
}

cluster() {
  k() { kubectl --context kind-drukrescue "$@"; }
  if ! k get nodes >/dev/null 2>&1; then bad "cluster 'drukrescue' is not reachable" "make kind-up"; return; fi
  n=$(k get nodes --no-headers | grep -c ' Ready'); if [ "$n" = 3 ]; then ok "3 nodes ready"; else bad "$n of 3 nodes ready" "kubectl get nodes"; fi
  apps=$(k -n argocd get applications --no-headers 2>/dev/null)
  total=$(grep -c . <<<"$apps"); not=$(awk '$2 != "Synced" || $3 != "Healthy" {print $1 "(" $2 "/" $3 ")"}' <<<"$apps" | paste -sd' ' -)
  if [ "$total" -ge 20 ] && [ -z "$not" ]; then ok "all $total ArgoCD applications Synced and Healthy"; else bad "ArgoCD: $total applications, not ready: ${not:-none}" "wait a few minutes; details in the ArgoCD UI"; fi
  for ns in drukrescue data monitoring argocd ingress-nginx; do
    waiting=$(k -n "$ns" get pods --no-headers 2>/dev/null | awk '{split($2, r, "/"); if (r[1] != r[2] && $3 != "Completed") print $1 "(" $3 ")"}' | paste -sd' ' -)
    if [ -z "$waiting" ]; then ok "pods ready in $ns"; else bad "pods not ready in $ns: $waiting" "ImagePullBackOff? run 'make kind-load'"; fi
  done
  metric=$(k get --raw "/apis/external.metrics.k8s.io/v1beta1/namespaces/drukrescue/rabbitmq_queue_messages_ready?labelSelector=queue%3Ddispatch.requests" 2>/dev/null | jq -r '.items[0].value // empty')
  if [ -n "$metric" ]; then ok "autoscaling metric answers (queue depth $metric)"; else bad "no external metric for the HPA" "wait a minute after Prometheus starts; docs/runbook.md"; fi
  hpa=$(k -n drukrescue get hpa dispatch -o jsonpath='{.spec.minReplicas}-{.spec.maxReplicas}' 2>/dev/null)
  if [ "$hpa" = 2-6 ]; then ok "Dispatch HPA 2-6"; else bad "Dispatch HPA missing" "env must be 'demo' in deploy/argocd/apps/values.yaml"; fi
  code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' -H 'Host: drukrescue.local' http://127.0.0.1/)
  if [ "$code" = 200 ]; then ok "web app answers"; else bad "web app answers $code" "kubectl -n ingress-nginx get pods -o wide (must run on the control-plane node)"; fi
  code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' -H 'Host: drukrescue.local' http://127.0.0.1/api/incidents)
  if [ "$code" = 401 ]; then ok "API answers (401 without a login, as it should)"; else bad "API answers $code, expected 401" "kubectl -n drukrescue logs deploy/gateway"; fi
  if host_ok; then ok "/etc/hosts has drukrescue.local"; else bad "/etc/hosts has no drukrescue.local" "$HOSTS_FIX"; fi
}

case "${1:-}" in
  preflight) preflight ;;
  cluster) cluster ;;
  *) echo "usage: $0 preflight|cluster"; exit 2 ;;
esac
echo
if [ "$fails" = 0 ]; then echo "All good."; else echo "$fails problem(s) to fix."; exit 1; fi
