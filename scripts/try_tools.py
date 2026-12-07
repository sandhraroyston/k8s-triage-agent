"""Call every tool by hand against one broken scenario and print what the model would see.

Usage (from the repo root, with a scenario running):
  uv run python scripts/try_tools.py <deployment> "<runbook search words>"

Examples:
  uv run python scripts/try_tools.py orders-api "PodCrashLooping exit code logs"
  uv run python scripts/try_tools.py report-worker "PodOOMKilled memory limit"
  uv run python scripts/try_tools.py payments "ContainerConfigError configmap key"
  uv run python scripts/try_tools.py storefront "readiness probe failed 404"
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.k8s import apps, core  # noqa: E402
from agent.tools import (  # noqa: E402
    describe_pod, get_pod_events, get_pod_logs, list_pods, promql_query, search_runbooks,
)

NS = "scenarios"


def show(title: str, output: str) -> None:
    print(f"\n{'=' * 20} {title} {'=' * 20}\n{output}")


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    deployment = sys.argv[1]
    runbook_query = sys.argv[2] if len(sys.argv) > 2 else deployment

    show("list_pods", list_pods.invoke({"namespace": NS, "deployment": deployment}))

    dep = apps.read_namespaced_deployment(deployment, NS)
    selector = ",".join(f"{k}={v}" for k, v in dep.spec.selector.match_labels.items())
    pods = core.list_namespaced_pod(NS, label_selector=selector).items
    if not pods:
        sys.exit("no pods found; is the scenario applied?")
    pod = pods[0].metadata.name

    show(f"describe_pod {pod}", describe_pod.invoke({"namespace": NS, "pod": pod}))
    show("get_pod_events", get_pod_events.invoke({"namespace": NS, "pod": pod}))
    show("get_pod_logs (current)", get_pod_logs.invoke({"namespace": NS, "pod": pod}))
    show("get_pod_logs (previous=True)", get_pod_logs.invoke({"namespace": NS, "pod": pod, "previous": True}))
    show("promql: restarts", promql_query.invoke(
        {"query": f'kube_pod_container_status_restarts_total{{namespace="{NS}", pod="{pod}"}}'}))
    show("promql: memory vs limit", promql_query.invoke(
        {"query": f'container_memory_working_set_bytes{{namespace="{NS}", pod="{pod}", container!=""}}'}))
    show("search_runbooks", search_runbooks.invoke({"query": runbook_query}))

    print("\nSafety checks:")
    print(" - wrong namespace:", list_pods.invoke({"namespace": "monitoring", "deployment": "x"}))
    print(" - missing pod:    ", describe_pod.invoke({"namespace": NS, "pod": "does-not-exist"}))


if __name__ == "__main__":
    main()