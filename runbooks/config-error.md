# CreateContainerConfigError

## Symptoms
- Alert ContainerConfigError
- Pod STATUS `CreateContainerConfigError`; the container never starts, so there are no logs
- Restart count stays at 0

## What to check
1. get_pod_events: the kubelet's event names the exact problem. Look for messages like:
   - `configmap "<name>" not found`
   - `couldn't find key <key> in ConfigMap <ns>/<name>`
   - `secret "<name>" not found`
   - `couldn't find key <key> in Secret <ns>/<name>`
2. describe_pod: list every `configMapKeyRef`, `secretKeyRef`, `envFrom` and volume that
   the container references.
3. Compare each reference with what exists in the namespace: is the object missing, or
   only one key? Check spelling and letter case, which must match exactly.
4. Check whether the reference is in the right namespace: a pod can only use ConfigMaps
   and Secrets from its own namespace.

## Usual causes
- ConfigMap or Secret not created yet, or created in another namespace
- Key renamed or misspelled in either the ConfigMap or the Deployment
- Deployment updated before the matching ConfigMap change was applied
- Secret created by another tool or pipeline that has not run yet

## Usual fixes
- Create the missing ConfigMap or Secret, or add the missing key
- Fix the name or key in the Deployment
- Mark the reference `optional: true` only if the app really works without it

## Safe automatic action
- None. Restarting or scaling cannot create the missing object. Escalate with the exact
  missing name and key taken from the events.