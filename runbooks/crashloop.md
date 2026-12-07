# Container crash-looping on start

## Symptoms
- Alert PodCrashLooping
- Pod STATUS `CrashLoopBackOff` or `Error`; restart count keeps rising
- Restarts slow down over time (Kubernetes backs off up to 5 minutes)

## What to check
1. get_pod_logs with previous=True: the current container may have just started and
   have no output yet. The crash reason is almost always in the previous run's last lines.
2. describe_pod: `lastState.terminated.exitCode` and `reason`.
   - 1: the application raised an error and exited
   - 2: misuse of a shell command or bad arguments
   - 126: command found but not executable (permissions)
   - 127: command or binary not found (wrong image or entrypoint)
   - 137: killed with SIGKILL; if the reason is OOMKilled, use the OOM runbook
   - 139: segmentation fault
   - 143: SIGTERM; usually a failing liveness probe or a shutdown
3. If reason is OOMKilled, stop here and follow oom.md.
4. get_pod_events: look for liveness probe failures, which also cause restarts.
5. describe_pod: check the command, args and environment variables the container gets.

## Usual causes
- Required environment variable or config missing → logs show a KeyError, "not set"
  or "required" message
- Cannot reach a dependency at start (database, queue, API) → connection errors in logs
- Wrong command, entrypoint or image → exit code 127 or "no such file"
- Bad config file or flag → parse or validation error in logs
- Liveness probe kills a healthy but slow app → events show "Liveness probe failed"

## Usual fixes
- Add the missing variable, Secret or ConfigMap entry
- Fix the command, args or image tag
- Fix or restore the dependency, or make the app retry instead of exiting
- Relax the liveness probe or add a startupProbe for slow starters

## Safe automatic action
- None in most cases: restarting a container that fails on start fails again.
- A restart can help only if the cause was a dependency that has since recovered;
  confirm that in the evidence before proposing it.