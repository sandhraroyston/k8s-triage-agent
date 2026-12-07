# Pod stuck in Pending

## Symptoms
- Pod STATUS `Pending` for more than a minute; no node assigned
- Deployment has fewer available replicas than desired
- PromQL: `kube_pod_status_phase{phase="Pending"} == 1`

## What to check
1. get_pod_events: look for `FailedScheduling`. The message lists why each node was
   rejected, for example:
   - `Insufficient memory` / `Insufficient cpu` → requests do not fit on any node
   - `didn't match Pod's node affinity/selector` → nodeSelector or affinity matches no node
   - `had untolerated taint` → node is tainted and the pod has no toleration
   - `pod has unbound immediate PersistentVolumeClaims` → storage is not ready
2. describe_pod: CPU and memory requests, nodeSelector, affinity, tolerations and volumes.
3. promql_query: how much is already requested on the node compared with what it can
   allocate:
   - `sum(kube_pod_container_resource_requests{resource="memory"})`
   - `kube_node_status_allocatable{resource="memory"}`
4. On a single-node cluster, any pod whose requests exceed what is left on that one node
   stays Pending.
5. If there are no events at all, check that the pod's scheduler and namespace quotas
   allow it.

## Usual causes
- Requests set higher than any node can fit (often a typo such as 8Gi instead of 800Mi)
- Cluster is full because other workloads requested the capacity
- nodeSelector or affinity points at a label no node has
- PersistentVolumeClaim waiting for a volume or a missing StorageClass

## Usual fixes
- Lower the requests to realistic values, or free capacity by removing unused workloads
- Fix the nodeSelector or affinity, or label a node to match
- Fix the PVC or StorageClass

## Safe automatic action
- None. Scaling up makes this worse: more pods that cannot be scheduled. Escalate with the
  FailedScheduling message.