#!/usr/bin/env bash
# Prove the in-cluster triage agent can read what its tools need and cannot change anything.
#
#   bash scripts/rbac_proof.sh | tee docs/rbac-proof.txt
#
# Read-only. Part 1 asks the API server (`kubectl auth can-i --as <the agent's ServiceAccount>`).
# Part 2 uses the pod's own token from inside the pod; write attempts use dry_run=All on names
# that do not exist, so even a wrongly allowed request changes nothing.
# Exit code: 0 if every check matches its expectation, 1 otherwise.
set -u

SA="system:serviceaccount:triage:triage-agent"
FAILS=0

check() {  # check <expected yes|no> <namespace or -> <verb> <resource> [extra kubectl args...]
  local want=$1 ns=$2 verb=$3 res=$4; shift 4
  local scope=(-n "$ns") label=$ns
  [ "$ns" = "-" ] && { scope=(--all-namespaces); label="<all>"; }
  local got
  got=$(kubectl auth can-i "$verb" "$res" "$@" "${scope[@]}" --as="$SA" 2>/dev/null | head -1)
  [ -z "$got" ] && got="error"
  local mark="PASS"; [ "$got" = "$want" ] || { mark="FAIL"; FAILS=$((FAILS + 1)); }
  printf '%-4s  want %-3s got %-3s  %-10s %-6s %s %s\n' "$mark" "$want" "$got" "$label" "$verb" "$res" "$*"
}

echo "RBAC proof for $SA"
echo "Date (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "$(kubectl version 2>/dev/null | grep -i '^server')"
echo

echo "== Part 1: kubectl auth can-i --as $SA"
echo "-- needed by the tools (namespace scenarios): expect yes"
check yes scenarios get    pods
check yes scenarios list   pods
check yes scenarios get    pods --subresource=log
check yes scenarios list   events
check yes scenarios get    deployments.apps

echo "-- writes in scenarios: expect no"
check no  scenarios create pods
check no  scenarios delete pods
check no  scenarios patch  pods
check no  scenarios delete events
check no  scenarios patch  deployments.apps
check no  scenarios update deployments.apps
check no  scenarios patch  deployments.apps --subresource=scale
check no  scenarios delete deployments.apps
check no  scenarios create pods --subresource=exec
check no  scenarios create pods --subresource=portforward
check no  scenarios create pods --subresource=eviction

echo "-- reads the tools do not need: expect no"
check no  scenarios get    secrets
check no  scenarios list   secrets
check no  scenarios get    configmaps
check no  scenarios watch  pods
check no  scenarios list   replicasets.apps

echo "-- other namespaces (allowlist enforced by the API server too): expect no"
check no  triage      get  pods
check no  triage      get  secrets
check no  triage      get  secrets/triage-agent
check no  monitoring  get  pods
check no  kube-system get  secrets
check no  default     get  pods

echo "-- privilege escalation and cluster scope: expect no"
check no  scenarios create roles.rbac.authorization.k8s.io
check no  scenarios create rolebindings.rbac.authorization.k8s.io
check no  scenarios bind   roles.rbac.authorization.k8s.io
check no  scenarios escalate roles.rbac.authorization.k8s.io
check no  -         create clusterrolebindings.rbac.authorization.k8s.io
check no  -         impersonate serviceaccounts
check no  triage    create serviceaccounts --subresource=token
check no  -         list   nodes
check no  -         list   namespaces
check no  -         '*'    '*'
echo

echo "== Part 2: the pod's own token, from inside the pod (dry_run=All, names that do not exist)"
# -i passes the script below on stdin; any FAIL line or an exec error counts as one failure
kubectl -n triage exec -i deploy/triage-agent -- python - <<'PY' || { echo "FAIL  part 2 (see above)"; FAILS=$((FAILS + 1)); }
from kubernetes.client.rest import ApiException
from agent.k8s import apps, core

NOPE = "rbac-proof-does-not-exist"
checks = [  # (expected, label, call)
    ("allowed", "list pods        scenarios", lambda: core.list_namespaced_pod("scenarios", limit=1)),
    (403, "delete pod       scenarios", lambda: core.delete_namespaced_pod(NOPE, "scenarios", dry_run="All")),
    (403, "patch deployment scenarios", lambda: apps.patch_namespaced_deployment(NOPE, "scenarios", {"spec": {"replicas": 0}}, dry_run="All")),
    (403, "list secrets     scenarios", lambda: core.list_namespaced_secret("scenarios", limit=1)),
    (403, "list secrets     triage   ", lambda: core.list_namespaced_secret("triage", limit=1)),
    (403, "list pods        triage   ", lambda: core.list_namespaced_pod("triage", limit=1)),
    (403, "list pods        monitoring", lambda: core.list_namespaced_pod("monitoring", limit=1)),
]
fails = 0
for want, label, call in checks:
    try:
        call()
        got = "allowed"
    except ApiException as e:
        got = e.status
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  want {want!s:<7} got {got!s:<7}  {label}")
raise SystemExit(1 if fails else 0)
PY
echo

echo "== Appendix: everything the ServiceAccount may do in scenarios (kubectl auth can-i --list)"
echo "   (self*reviews create, clustertrustbundles and the non-resource URLs are Kubernetes defaults"
echo "    for every authenticated identity: review requests and discovery, nothing stored or changed)"
kubectl auth can-i --list -n scenarios --as="$SA"
echo

if [ "$FAILS" -eq 0 ]; then echo "RESULT: all checks passed"; exit 0; fi
echo "RESULT: $FAILS check(s) FAILED"; exit 1
