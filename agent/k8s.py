"""Kubernetes API clients shared by the tools.

Inside the cluster (Phase 5) the pod uses its service account; on your laptop
it falls back to ~/.kube/config. Same code in both places.
"""
from kubernetes import client, config

try:
    config.load_incluster_config()
except config.ConfigException:
    config.load_kube_config()

core = client.CoreV1Api()   # pods, logs, events
apps = client.AppsV1Api()   # deployments