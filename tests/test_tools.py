"""describe_pod on a fake pod: no cluster call (the API client is replaced)."""
import json

from kubernetes.client import (V1Container, V1ContainerPort, V1HTTPGetAction, V1ObjectMeta, V1Pod, V1PodSpec,
                               V1PodStatus, V1Probe)

import agent.tools as tools


class FakeCore:
    def __init__(self, pod):
        self.pod = pod

    def read_namespaced_pod(self, name, namespace):
        return self.pod


def _pod(ports):
    probe = V1Probe(http_get=V1HTTPGetAction(path="/", port=8080), period_seconds=5)
    web = V1Container(name="web", image="nginx:1.27-alpine", ports=ports, readiness_probe=probe)
    return V1Pod(metadata=V1ObjectMeta(name="catalog-abc"), spec=V1PodSpec(containers=[web]),
                 status=V1PodStatus(phase="Running"))


def test_describe_pod_lists_declared_ports(monkeypatch):
    monkeypatch.setattr(tools, "ALLOWED_NAMESPACES", {"scenarios"})
    declared = [V1ContainerPort(name="http", container_port=80, protocol="TCP")]
    monkeypatch.setattr(tools, "core", FakeCore(_pod(declared)))
    web = json.loads(tools.describe_pod.invoke({"namespace": "scenarios", "pod": "catalog-abc"}))["containers"][0]
    assert web["ports"] == [{"name": "http", "container_port": 80, "protocol": "TCP"}]
    assert web["readiness_probe"]["http_get"] == "path / port 8080"   # probe and port now side by side

    # readiness-02 as written declares no ports: an explicit empty list, not a missing field
    monkeypatch.setattr(tools, "core", FakeCore(_pod(None)))
    web = json.loads(tools.describe_pod.invoke({"namespace": "scenarios", "pod": "catalog-abc"}))["containers"][0]
    assert web["ports"] == []
