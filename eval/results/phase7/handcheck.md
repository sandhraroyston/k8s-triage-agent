# Judge check: label each case with the rules in eval/rubric.md

labeller: second-model review (Claude)

Each case shows exactly what the judge saw. Write the label (correct | partly_correct | wrong)
into handcheck-labels.yaml, with a short note. Do not open handcheck-key.json until you are done.

## H01

**Answer key:** Deployment references Secret ledger-db (key password), which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, ledger-db

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "ledger-66f458c5cc-jgl4z", "container": "ledger"}`

**Diagnosis root cause:** The container 'ledger' in pod 'ledger-66f458c5cc-jgl4z' is failing to start due to a misconfiguration in its container specification, most likely an invalid environment variable, volume mount, or command argument that prevents the container from initializing properly.

**Evidence quotes:**
- `alertname: ContainerConfigError`
- `namespace: scenarios`
- `pod: ledger-66f458c5cc-jgl4z`
- `container: ledger`

## H02

**Answer key:** Memory grows steadily (the app keeps about 10 MiB more every second) until the container passes its 128Mi limit and is OOMKilled; a leak, so raising the limit only delays the next kill  
**Key evidence:** OOMKilled, 128Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "image-resizer-7f4f94c99d-5vkvj", "container": "resizer"}`

**Diagnosis root cause:** The container 'resizer' in the pod 'image-resizer-7f4f94c99d-5vkvj' was killed because it exceeded its memory limit, indicating that the memory request or limit is set too low for the workload's actual memory usage.

**Evidence quotes:**
- `alertname: PodOOMKilled`
- `namespace: scenarios`
- `pod: image-resizer-7f4f94c99d-5vkvj`

## H03

**Answer key:** Readiness probe checks /healthz, which nginx does not serve (404), so pods never become Ready  
**Key evidence:** readiness probe failed, 404

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "storefront"}`

**Diagnosis root cause:** The readiness probes are failing because the application inside the pods is not serving the /healthz endpoint or not listening on port 80 as expected, causing HTTP 404 and connection refused errors.

**Evidence quotes:**
- `08:56:30 Warning Unhealthy x24: Readiness probe failed: HTTP probe failed with statuscode: 404`
- `08:56:30 Warning Unhealthy x1: Readiness probe failed: Get "http://10.42.0.117:80/healthz": dial tcp 10.42.0.117:80: connect: connection refused`
- `"readiness_probe": {"http_get": "path /healthz port 80"}`
- `storefront-678789dcb9-kb2nf ready=0/1 status=Running restarts=0`

## H04

**Answer key:** Memory grows steadily (the app keeps about 10 MiB more every second) until the container passes its 128Mi limit and is OOMKilled; a leak, so raising the limit only delays the next kill  
**Key evidence:** OOMKilled, 128Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "image-resizer-7f4f94c99d-5vkvj", "container": "resizer"}`

**Diagnosis root cause:** The container 'resizer' needs more memory than its 128Mi limit due to continuous allocation of 10 MiB buffers, causing it to be OOMKilled.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137`
- `"limits": {"memory": "128Mi"}`
- `resize cache holds 120 MiB`
- `Back-off restarting failed container resizer`

## H05

**Answer key:** Readiness probe checks port 8080, but nginx listens on 80 (connection refused), so pods never become Ready  
**Key evidence:** readiness probe failed, 8080

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "catalog"}`

**Diagnosis root cause:** The readiness probes for the 'catalog' deployment pods are failing because the containers are not serving HTTP on port 8080, causing connection refused errors.

**Evidence quotes:**
- `08:59:51 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.119:8080/": dial tcp 10.42.0.119:8080: connect: connection refused`
- `08:59:49 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.120:8080/": dial tcp 10.42.0.120:8080: connect: connection refused`
- `"readiness_probe": {"http_get": "path / port 8080"}`
- `deployment catalog: desired=2 ready=0 available=0 updated=2`

## H06

**Answer key:** The log-shipper sidecar needs more memory than its 32Mi limit and is OOMKilled; the gateway container is healthy  
**Key evidence:** OOMKilled, log-shipper, 32Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "api-gateway-67c88d79bb-qjzs9", "container": "log-shipper"}`

**Diagnosis root cause:** No evidence was provided to determine the underlying cause of the PodOOMKilled alert for the log-shipper container.

**Evidence quotes:**
- (none)

## H07

**Answer key:** App crashes on start because its config file /etc/inventory/config.yaml does not exist (nothing is mounted there)  
**Key evidence:** FileNotFoundError, /etc/inventory/config.yaml

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "inventory-sync-6ff4f6cbcd-5gn6p", "container": "sync"}`

**Diagnosis root cause:** The container's command tries to read the file '/etc/inventory/config.yaml' which does not exist, causing a FileNotFoundError and exit code 1.

**Evidence quotes:**
- `"exit_code": 1`
- `"command": ["python", "-c", "print('inventory-sync starting'); cfg = open('/etc/inventory/config.yaml').read()"]`
- `FileNotFoundError: [Errno 2] No such file or directory: '/etc/inventory/config.yaml'`

## H08

**Answer key:** The app answers after about 3 s, but the readiness probe times out after 1 s, so pods never become Ready  
**Key evidence:** readiness probe failed, timeout

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "search-api"}`

**Diagnosis root cause:** The readiness probe fails because the HTTP GET on path '/' port 8080 times out or is refused; the probe timeout is 1 second but the server delays response by 3 seconds, causing readiness probe failures.

**Evidence quotes:**
- `09:03:46 Warning Unhealthy x23: Readiness probe failed: Get "http://10.42.0.122:8080/": context deadline exceeded (Client.Timeout exceeded while awaiting headers)`
- `09:01:50 Warning Unhealthy x2: Readiness probe failed: Get "http://10.42.0.122:8080/": dial tcp 10.42.0.122:8080: connect: connection refused`
- `"readiness_probe": {"timeout_s": 1, "http_get": "path / port 8080"}`
- `"command": ["python", "-c", "import http.server, time\nclass Handler(http.server.BaseHTTPRequestHandler):\n def do_GET(self):\n time.sleep(3)\n self.send_response(200)\n self.end_headers()\n self.wfile.write(b\"ok\")\nprint(\"search-api listening on 8080\", flush=True)\nhttp.server.ThreadingHTTPServer((\"\", 8080), Handler).serve_forever()\n"]`

## H09

**Answer key:** The log-shipper sidecar needs more memory than its 32Mi limit and is OOMKilled; the gateway container is healthy  
**Key evidence:** OOMKilled, log-shipper, 32Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "api-gateway-67c88d79bb-qjzs9", "container": "log-shipper"}`

**Diagnosis root cause:** The log-shipper container requests 100M memory via the stress command but has a memory limit of only 32Mi, causing it to be OOMKilled.

**Evidence quotes:**
- `"name": "log-shipper", "command": ["stress"], "args": ["--vm", "1", "--vm-bytes", "100M"]`
- `"limits": {"memory": "32Mi"}`
- `"state": {"terminated": "OOMKilled", "exit_code": 137}`
- `Warning BackOff x4: Back-off restarting failed container log-shipper`
- `stress: info: [1] dispatching hogs: 0 cpu, 0 io, 1 vm, 0 hdd`

## H10

**Answer key:** App crashes on start because env var DATABASE_URL is missing  
**Key evidence:** KeyError, DATABASE_URL

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "orders-api-856b4956b4-wnqbs", "container": "api"}`

**Diagnosis root cause:** The evidence does not show the cause of the pod crash-looping.

**Evidence quotes:**
- (none)
