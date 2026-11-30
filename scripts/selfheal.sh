#!/usr/bin/env bash
# Self-healing evidence (TASKS.md C4, demo step 8): delete one pod of a Deployment and measure the
# time until the Deployment is fully Ready again with a replacement pod. Target: < 30 s.
#
#   scripts/selfheal.sh [service=incident] [runs=3]
#
# Writes a copy of the output to loadtest/results/selfheal-<service>-<timestamp>.txt.
set -euo pipefail

# These commands must never reach a real cluster that happens to be the current kubectl context.
case "$(kubectl config current-context 2>/dev/null)" in
  kind-*) ;;
  *) echo "Refusing to run: the kubectl context is '$(kubectl config current-context 2>/dev/null)', not a Kind cluster."
     echo "Switch with: kubectl config use-context kind-drukrescue"; exit 1 ;;
esac

SVC=${1:-incident}
RUNS=${2:-3}
NS=${NAMESPACE:-drukrescue}
SEL="app.kubernetes.io/name=${SVC}"
OUT="loadtest/results/selfheal-${SVC}-$(date +%Y%m%d-%H%M%S).txt"
mkdir -p loadtest/results

now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }

ready_pods() {  # names of pods with Ready=True, one per line
  kubectl -n "$NS" get pods -l "$SEL" -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.conditions[?(@.type=="Ready")].status}{" "}{.metadata.deletionTimestamp}{"\n"}{end}' \
    | awk '$2 == "True" && $3 == "" {print $1}'
}

{
  echo "Self-healing test: deployment/${SVC} in namespace ${NS}, ${RUNS} runs, $(date -u +%FT%TZ)"
  want=$(kubectl -n "$NS" get deploy "$SVC" -o jsonpath='{.spec.replicas}')
  echo "desired replicas: ${want}"
  kubectl -n "$NS" rollout status deploy/"$SVC" --timeout=120s >/dev/null

  total=0
  for run in $(seq 1 "$RUNS"); do
    before=$(ready_pods)
    victim=$(echo "$before" | head -1)
    [ -n "$victim" ] || { echo "no Ready pod for ${SEL}"; exit 1; }
    start=$(now)
    kubectl -n "$NS" delete pod "$victim" --wait=false >/dev/null
    while :; do
      current=$(ready_pods)
      n=$(echo "$current" | grep -c . || true)
      new=$(comm -13 <(echo "$before" | sort) <(echo "$current" | sort) | head -1)
      if [ "$n" -ge "$want" ] && [ -n "$new" ]; then break; fi
      if python3 -c "import sys; sys.exit(0 if $(now) - $start > 120 else 1)"; then echo "run ${run}: timed out after 120 s"; exit 1; fi
      sleep 0.5
    done
    secs=$(python3 -c "print(f'{$(now) - $start:.1f}')")
    total=$(python3 -c "print($total + $secs)")
    echo "run ${run}: deleted ${victim} -> ${new} Ready, ${want}/${want} Ready after ${secs} s"
    sleep 5
  done
  avg=$(python3 -c "print(f'{$total / $RUNS:.1f}')")
  verdict=$(python3 -c "print('PASS' if $avg < 30 else 'FAIL')")
  echo "average time to Ready: ${avg} s (target < 30 s) -> ${verdict}"
  kubectl -n "$NS" get pods -l "$SEL" -o wide
} | tee "$OUT"
echo "saved ${OUT}"
