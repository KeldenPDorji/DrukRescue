#!/usr/bin/env bash
# Zero-downtime evidence (TASKS.md C4, demo step 9): k6 at a low rate while a Deployment rolls.
# Pass = k6 reports 0 failed requests (its thresholds make it exit non-zero otherwise).
#
#   CITIZEN_EMAIL=... CITIZEN_PASSWORD=... scripts/zero-downtime.sh [service=incident]
#
# MODE=restart (default): `kubectl rollout restart` = the same rolling update as a new image, no Git needed.
#   ArgoCD may show the Deployment OutOfSync afterwards (restartedAt annotation); syncing is harmless.
# MODE=gitops: only runs k6 for DURATION (default 180s). Push the image-tag change in Git meanwhile
#   and let ArgoCD roll it out. This is the real demo step 9.
# Env: BASE_URL (http://drukrescue.local), RATE (5/s), DURATION, NAMESPACE (drukrescue).
set -euo pipefail

# These commands must never reach a real cluster that happens to be the current kubectl context.
case "$(kubectl config current-context 2>/dev/null)" in
  kind-*) ;;
  *) echo "Refusing to run: the kubectl context is '$(kubectl config current-context 2>/dev/null)', not a Kind cluster."
     echo "Switch with: kubectl config use-context kind-drukrescue"; exit 1 ;;
esac

SVC=${1:-incident}
NS=${NAMESPACE:-drukrescue}
MODE=${MODE:-restart}
export BASE_URL=${BASE_URL:-http://drukrescue.local}
: "${CITIZEN_EMAIL:?set CITIZEN_EMAIL}" "${CITIZEN_PASSWORD:?set CITIZEN_PASSWORD}"
mkdir -p loadtest/results

if [ "$MODE" = gitops ]; then
  echo "k6 runs for ${DURATION:-180s}: change the ${SVC} image tag in Git now and let ArgoCD roll it out."
  exec k6 run -e BASE_URL="$BASE_URL" -e CITIZEN_EMAIL="$CITIZEN_EMAIL" -e CITIZEN_PASSWORD="$CITIZEN_PASSWORD" -e RATE="${RATE:-5}" -e DURATION="${DURATION:-180s}" \
    loadtest/steady.js
fi

k6 run -e BASE_URL="$BASE_URL" -e CITIZEN_EMAIL="$CITIZEN_EMAIL" -e CITIZEN_PASSWORD="$CITIZEN_PASSWORD" -e RATE="${RATE:-5}" -e DURATION="${DURATION:-90s}" \
  loadtest/steady.js & K6=$!
trap 'kill $K6 2>/dev/null || true' INT TERM

sleep 10  # some traffic before the rollout starts
echo ">>> rolling deployment/${SVC} at $(date -u +%T)"
kubectl -n "$NS" rollout restart deploy/"$SVC"
kubectl -n "$NS" rollout status deploy/"$SVC" --timeout=300s
echo ">>> rollout finished at $(date -u +%T); k6 keeps going until DURATION ends"

if wait $K6; then
  echo "PASS: 0 failed requests during the rolling update of ${SVC}"
else
  echo "FAIL: k6 thresholds crossed (see the summary above / loadtest/results/steady-*.txt)"
  exit 1
fi
