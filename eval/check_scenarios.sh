#!/usr/bin/env bash
# Phase 7 step 5: break each scenario once (no agent, no model calls), check that it fails as planned and
# fires its expected alert, print what the agent and baseline will see, then clean up.
#
#   bash eval/check_scenarios.sh [scenario ...] 2>&1 | tee eval/scenario-checks.txt
#   (no arguments = all 12, in expected.yaml order)
#
# CHANGES THE CLUSTER: applies and deletes scenario manifests in `scenarios`. It refuses to start unless
# the Alertmanager silence on namespace="scenarios" is active, so no alert reaches the in-cluster agent.
set -u
cd "$(dirname "$0")/.."

AM_POD=alertmanager-kps-kube-prometheus-stack-alertmanager-0
amtool() { kubectl -n monitoring exec "$AM_POD" -c alertmanager -- amtool "$@" --alertmanager.url=http://localhost:9093; }

if [ $# -gt 0 ]; then LIST=("$@"); else
  mapfile -t LIST < <(uv run python -c "from eval.alerts import load_expected; print('\n'.join(load_expected()))")
fi

echo "Scenario check $(date -u +%FT%TZ): ${LIST[*]}"
SILENCE=$(amtool silence query -q 'namespace="scenarios"' 2>/dev/null | head -1)
if [ -z "$SILENCE" ]; then
  echo "ABORT: no active silence for namespace=\"scenarios\"; alerts would start paid runs in the pod"; exit 1
fi
echo "silence active: $SILENCE"

echo "== cleanup of any scenario left over"
for f in scenarios/*-0*.yaml; do kubectl delete -f "$f" --ignore-not-found --wait=true >/dev/null; done
kubectl -n scenarios get pods 2>&1

FAILED=()
for s in "${LIST[@]}"; do
  dep=$(uv run python -c "from eval.alerts import scenario_deployment; print(scenario_deployment('$s'))")
  echo; echo "########## $s (deployment $dep) $(date -u +%T)"
  kubectl apply -f "scenarios/$s.yaml"
  start=$(date +%s)
  uv run python -m eval.alerts "$s" --wait 480; rc=$?
  echo "-- alert after $(( $(date +%s) - start )) s (exit $rc)"
  echo "-- pod"
  kubectl -n scenarios get pods -l "app=$dep"
  kubectl -n scenarios get pod -l "app=$dep" -o jsonpath='{range .items[*].status.containerStatuses[*]}{"   "}{.name}{" ready="}{.ready}{" restarts="}{.restartCount}{" waiting="}{.state.waiting.reason}{" last="}{.lastState.terminated.reason}{"\n"}{end}'
  echo "-- events (unique, this deployment's pods)"
  kubectl -n scenarios get events -o custom-columns=OBJ:.involvedObject.name,REASON:.reason,MSG:.message --no-headers \
    | grep "^$dep-" | grep -vE ' (Scheduled|Pulling|Pulled|Created|Started|Killing|SuccessfulCreate) ' \
    | awk '{ $1=""; print }' | sort -u | tail -5
  echo "-- logs (previous container if it restarted, else current; last 3 lines per container)"
  kubectl -n scenarios logs "deploy/$dep" --all-containers --previous --tail=3 2>/dev/null \
    || kubectl -n scenarios logs "deploy/$dep" --all-containers --tail=3 2>&1 | head -6
  [ $rc -ne 0 ] && FAILED+=("$s")
  kubectl delete -f "scenarios/$s.yaml" --wait=true
  kubectl -n scenarios wait --for=delete pod -l "app=$dep" --timeout=120s >/dev/null 2>&1
done

echo
if [ ${#FAILED[@]} -eq 0 ]; then echo "RESULT: every scenario fired its expected alert"; exit 0; fi
echo "RESULT: no alert for: ${FAILED[*]}"; exit 1
