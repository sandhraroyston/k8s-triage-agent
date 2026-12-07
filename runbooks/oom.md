# Container OOMKilled

## Symptoms
- Alert PodOOMKilled, often followed a minute later by PodCrashLooping
- Pod restarts repeatedly; `lastState.terminated.reason` is `OOMKilled`
- Exit code 137 (the kernel killed the process with SIGKILL)

## What to check
1. describe_pod: confirm `lastState.terminated.reason = OOMKilled`, note the memory
   limit and request, and the restart count.
2. promql_query: compare real usage with the limit:
   - `container_memory_working_set_bytes{namespace="<ns>", pod="<pod>", container!=""}`
   - `kube_pod_container_resource_limits{namespace="<ns>", pod="<pod>", resource="memory"}`
   If usage sits at the limit right before each restart, the limit is the problem.
3. get_pod_logs with previous=True: does the app log a large job, a batch size, or
   steadily growing caches before it dies?
4. Decide between:
   - Spike: usage jumps quickly to the limit (big request, batch job, file load)
   - Leak: usage climbs slowly over minutes or hours until it hits the limit
   - Limit far too low: usage hits the limit almost immediately after start

## Usual causes
- Memory limit set lower than the workload needs → OOM soon after every start
- Memory leak → OOM after a steady climb, at roughly regular intervals
- One oversized input or batch → OOM only when that work arrives
- JVM, Node.js or Python runtime sized beyond the container limit

## Usual fixes
- Raise the memory limit (and request) to what the workload really uses, plus headroom
- Fix the leak, or reduce batch size or concurrency
- For runtimes with their own heap setting, set it below the container limit

## Safe automatic action
- None. A restart or scale-up does not help: the new pod will be OOMKilled again.
- Escalate with the measured peak usage and the current limit.