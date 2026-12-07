# Pods running but not Ready

## Symptoms
- Alert DeploymentReplicasUnavailable
- Pod STATUS `Running` but READY `0/1`; restart count usually 0
- Service sends no traffic to these pods

## What to check
1. get_pod_events: look for `Readiness probe failed` and the detail after it:
   - `HTTP probe failed with statuscode: 404` → the path is wrong
   - `HTTP probe failed with statuscode: 500` or `503` → the app reports itself unhealthy
   - `connection refused` → wrong port, or the app is not listening yet
   - `context deadline exceeded` / timeout → the app is too slow to answer the probe
2. describe_pod: the probe's type, path, port, initialDelaySeconds, periodSeconds,
   timeoutSeconds and failureThreshold.
3. get_pod_logs: is the app up? Does it log requests to the probe path, and what does it
   answer?
4. Compare the probe port with the container port the app actually listens on.
5. promql_query: `kube_pod_status_ready{namespace="<ns>", condition="true"}` to see whether
   pods were ever Ready (a regression) or never (a new misconfiguration).

## Usual causes
- Probe path does not exist in the app → 404
- Probe port does not match the app's port → connection refused
- App starts slowly and fails the first probes → passes later; needs a longer
  initialDelaySeconds or a startupProbe
- App's own health check fails because a dependency is down → 500 or 503, logs mention
  the dependency

## Usual fixes
- Correct the probe path or port in the Deployment
- Add a startupProbe or raise initialDelaySeconds for slow starters
- Fix the dependency the health check depends on

## Safe automatic action
- None when the probe itself is wrong: restarted pods fail the same probe.
- Escalate with the probe settings and the status code from the events.