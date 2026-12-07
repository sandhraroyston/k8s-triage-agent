"""Alert matching for the Phase 7 runner, on fake Alertmanager data (no cluster)."""
from eval.alerts import load_expected, matching_alerts, scenario_deployment, seen_by_agent


def _alert(name, ns="scenarios", starts="2026-12-07T10:00:00Z", **labels):
    return {"labels": {"alertname": name, "namespace": ns, **labels}, "annotations": {},
            "startsAt": starts, "fingerprint": "fp", "status": {"state": "suppressed", "silencedBy": ["s1"]}}


def test_every_expected_scenario_has_a_manifest_with_a_deployment():
    names = {k: scenario_deployment(k) for k in load_expected()}
    assert len(names) == 12
    assert names["crashloop-02"] == "inventory-sync"
    assert names["oom-03"] == "api-gateway"
    assert names["config-03"] == "ledger"
    assert len(set(names.values())) == 12          # every scenario has its own Deployment


def test_matching_by_pod_name_and_by_deployment_label():
    alerts = [
        _alert("PodCrashLooping", pod="catalog-6d4b9c-x7k2p", container="web", starts="2026-12-07T10:02:00Z"),
        _alert("PodCrashLooping", pod="catalog-v2-6d4b9c-x7k2p"),    # other Deployment, same prefix
        _alert("PodCrashLooping", ns="other", pod="catalog-6d4b9c-aaaaa"),
        _alert("PodOOMKilled", pod="catalog-6d4b9c-x7k2p"),           # other alert
        _alert("PodCrashLooping", pod="catalog-6d4b9c-bbbbb", starts="2026-12-07T10:01:00Z"),
    ]
    found = matching_alerts(alerts, "PodCrashLooping", "catalog")
    assert [a["labels"]["pod"] for a in found] == ["catalog-6d4b9c-bbbbb", "catalog-6d4b9c-x7k2p"]  # by startsAt
    dru = [_alert("DeploymentReplicasUnavailable", deployment="catalog")]
    assert matching_alerts(dru, "DeploymentReplicasUnavailable", "catalog") == dru


def test_seen_by_agent_keeps_only_alert_summary_fields():
    a = _alert("PodOOMKilled", pod="api-gateway-1-2", container="log-shipper", reason="OOMKilled",
               uid="u", job="kube-state-metrics")
    assert seen_by_agent(a) == {"alertname": "PodOOMKilled", "namespace": "scenarios",
                                "pod": "api-gateway-1-2", "container": "log-shipper"}
