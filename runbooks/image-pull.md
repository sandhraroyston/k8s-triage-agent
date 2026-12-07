# Image pull failures

## Symptoms
- Pod STATUS `ErrImagePull`, then `ImagePullBackOff`
- The container never starts, so there are no logs
- PromQL: `kube_pod_container_status_waiting_reason{reason=~"ErrImagePull|ImagePullBackOff"} == 1`

## What to check
1. get_pod_events: the `Failed to pull image` event says why. Look for:
   - `not found` / `manifest unknown` → the tag or image name does not exist
   - `pull access denied` / `unauthorized` / `authentication required` → private image,
     missing or wrong credentials
   - `i/o timeout` / `no such host` → the node cannot reach the registry (network or DNS)
   - `toomanyrequests` → registry rate limit (common with Docker Hub)
2. describe_pod: the full image reference (registry, name, tag) and any
   `imagePullSecrets`.
3. Check the reference for typos, a missing registry prefix, or a tag that was never
   pushed.
4. For a locally built image on k3s: was it imported into k3s (`k3s ctr images import`)?
   If so, `imagePullPolicy` must be `IfNotPresent` or `Never`, not `Always`.

## Usual causes
- Typo in the image name or a tag that does not exist
- Private registry without an imagePullSecret
- Image built locally but not imported into the cluster
- Registry rate limit or a network problem from the node

## Usual fixes
- Correct the image name or tag
- Create the registry Secret and reference it in `imagePullSecrets`
- Import the image into k3s and set an appropriate `imagePullPolicy`
- Wait out or authenticate to avoid rate limits

## Safe automatic action
- None. Restarting does not change the image reference or credentials. Escalate with the
  exact image reference and the event message.