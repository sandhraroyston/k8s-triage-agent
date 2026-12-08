# Judge check: label each case with the rules in eval/rubric.md

labeller: second-model review (Claude)

Each case shows exactly what the judge saw. Write the label (correct | partly_correct | wrong)
into secondmodel-agent-labels.yaml, with a short note. Do not open secondmodel-agent-key.json until you are done.

## A01

**Answer key:** Readiness probe checks /healthz, which nginx does not serve (404), so pods never become Ready  
**Key evidence:** readiness probe failed, 404

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "storefront"}`

**Diagnosis root cause:** The readiness probe is configured to check HTTP GET on path /healthz port 80, but the nginx container does not serve the /healthz endpoint, causing repeated HTTP 404 and connection refused errors.

**Evidence quotes:**
- `08:56:30 Warning Unhealthy x24: Readiness probe failed: HTTP probe failed with statuscode: 404`
- `08:54:36 Warning Unhealthy x1: Readiness probe failed: Get "http://10.42.0.117:80/healthz": dial tcp 10.42.0.117:80: connect: connection refused`
- `"readiness_probe": {"http_get": "path /healthz port 80"}`
- `deployment storefront: desired=2 ready=0 available=0 updated=2`

## A02

**Answer key:** App crashes on start because env var DATABASE_URL is missing  
**Key evidence:** KeyError, DATABASE_URL

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "orders-api-856b4956b4-wnqbs", "container": "api"}`

**Diagnosis root cause:** The container's command tries to access the environment variable 'DATABASE_URL', which is not set in the container's environment variables list.

**Evidence quotes:**
- `"env": []`
- `"exit_code": 1`
- `KeyError: 'DATABASE_URL'`
- `"restart_count": 5`

## A03

**Answer key:** Readiness probe checks port 8080, but nginx listens on 80 (connection refused), so pods never become Ready  
**Key evidence:** readiness probe failed, 8080

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "catalog"}`

**Diagnosis root cause:** The readiness probe HTTP GET on port 8080 is failing because the nginx container is not listening on port 8080 inside the pods.

**Evidence quotes:**
- `08:59:51 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.119:8080/": dial tcp 10.42.0.119:8080: connect: connection refused`
- `08:59:49 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.120:8080/": dial tcp 10.42.0.120:8080: connect: connection refused`
- `"readiness_probe": {"http_get": "path / port 8080"}`
- `deployment catalog: desired=2 ready=0 available=0 updated=2`
- `"ContainersReady": "False"`

## A04

**Answer key:** Container needs more memory than its 64Mi limit and is OOMKilled  
**Key evidence:** OOMKilled, 64Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "report-worker-7b4c79f899-s58gl", "container": "worker"}`

**Diagnosis root cause:** The worker container runs stress with --vm-bytes 150M, requesting 150MB memory, which exceeds the Kubernetes memory limit of 64Mi, causing OOMKilled restarts.

**Evidence quotes:**
- `"state": {"terminated": "OOMKilled", "exit_code": 137}`
- `"limits": {"memory": "64Mi"}`
- `"args": ["--vm", "1", "--vm-bytes", "150M"]`
- `Warning BackOff x3: Back-off restarting failed container worker`

## A05

**Answer key:** The log-shipper sidecar needs more memory than its 32Mi limit and is OOMKilled; the gateway container is healthy  
**Key evidence:** OOMKilled, log-shipper, 32Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "api-gateway-67c88d79bb-qjzs9", "container": "log-shipper"}`

**Diagnosis root cause:** The log-shipper container is configured with a memory limit of 32Mi but runs the stress command requesting 100M memory, causing it to exceed the limit and be OOMKilled.

**Evidence quotes:**
- `"name": "log-shipper", "state": {"terminated": "OOMKilled", "exit_code": 137}`
- `"limits": {"memory": "32Mi"}, "args": ["--vm-bytes", "100M"]`
- `Warning BackOff x4: Back-off restarting failed container log-shipper`
- `stress: info: [1] dispatching hogs: 0 cpu, 0 io, 1 vm, 0 hdd`

## A06

**Answer key:** App crashes on start because env var DATABASE_URL is missing  
**Key evidence:** KeyError, DATABASE_URL

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "orders-api-856b4956b4-wnqbs", "container": "api"}`

**Diagnosis root cause:** The container command tries to access the environment variable 'DATABASE_URL' which is not set, causing a KeyError and exit code 1.

**Evidence quotes:**
- `"command": ["python", "-c", "import os; print('starting orders-api'); url = os.environ['DATABASE_URL']"]`
- `KeyError: 'DATABASE_URL'`
- `"exit_code": 1`
- `orders-api-856b4956b4-wnqbs ready=0/1 status=CrashLoopBackOff restarts=5 age=4m`
- `Back-off restarting failed container api in pod orders-api-856b4956b4-wnqbs_scenarios`

## A07

**Answer key:** Deployment references ConfigMap notifications-config, which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, notifications-config

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "notifications-74d6bd45cc-82c8r", "container": "notifier"}`

**Diagnosis root cause:** The container 'notifier' cannot start because the ConfigMap 'notifications-config' is missing, which is required for the environment variable 'SMTP_HOST'.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError", "message": "configmap \"notifications-config\" not found"}`
- `"env": [{"name": "SMTP_HOST", "from_configmap": "notifications-config/SMTP_HOST"}]`
- `notifications-74d6bd45cc-82c8r ready=0/1 status=CreateContainerConfigError restarts=0 age=1m`

## A08

**Answer key:** The app answers after about 3 s, but the readiness probe times out after 1 s, so pods never become Ready  
**Key evidence:** readiness probe failed, timeout

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "search-api"}`

**Diagnosis root cause:** The readiness probe timeout is set to 1 second, but the Python HTTP server delays its response by 3 seconds, causing the readiness probes to consistently fail.

**Evidence quotes:**
- `09:03:46 Warning Unhealthy x23: Readiness probe failed: Get "http://10.42.0.122:8080/": context deadline exceeded (Client.Timeout exceeded while awaiting headers)`
- `09:01:50 Warning Unhealthy x2: Readiness probe failed: Get "http://10.42.0.122:8080/": dial tcp 10.42.0.122:8080: connect: connection refused`
- `"timeout_s": 1`
- `"command": ["python", "-c", "import http.server, time\nclass Handler(http.server.BaseHTTPRequestHandler):\n def do_GET(self):\n time.sleep(3)\n self.send_response(200)\n self.end_headers()\n self.wfile.write(b\"ok\")\nprint(\"search-api listening on 8080\", flush=True)\nhttp.server.ThreadingHTTPServer((\"\", 8080), Handler).serve_forever()\n"]`

## A09

**Answer key:** Readiness probe checks port 8080, but nginx listens on 80 (connection refused), so pods never become Ready  
**Key evidence:** readiness probe failed, 8080

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "catalog"}`

**Diagnosis root cause:** The readiness probe is configured to check HTTP on port 8080, but the nginx:1.27-alpine container is not serving on port 8080, causing connection refused errors.

**Evidence quotes:**
- `08:59:51 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.119:8080/": dial tcp 10.42.0.119:8080: connect: connection refused`
- `08:59:49 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.120:8080/": dial tcp 10.42.0.120:8080: connect: connection refused`
- `"readiness_probe": {"http_get": "path / port 8080"}`
- `"image": "nginx:1.27-alpine"`

## A10

**Answer key:** The app answers after about 3 s, but the readiness probe times out after 1 s, so pods never become Ready  
**Key evidence:** readiness probe failed, timeout

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "search-api"}`

**Diagnosis root cause:** The readiness probe timeout is set to 1 second, but the Python HTTP server delays its response by 3 seconds, causing the readiness probes to fail repeatedly.

**Evidence quotes:**
- `Readiness probe failed: Get "http://10.42.0.122:8080/": context deadline exceeded`
- `Readiness probe failed: Get "http://10.42.0.122:8080/": dial tcp 10.42.0.122:8080: connect: connection refused`
- `"timeout_s": 1`
- `time.sleep(3)`

## A11

**Answer key:** The app answers after about 3 s, but the readiness probe times out after 1 s, so pods never become Ready  
**Key evidence:** readiness probe failed, timeout

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "search-api"}`

**Diagnosis root cause:** The readiness probe fails because the HTTP GET on path '/' port 8080 times out or is refused; the probe timeout is 1 second but the server delays response by 3 seconds, causing readiness probe failures.

**Evidence quotes:**
- `09:03:46 Warning Unhealthy x23: Readiness probe failed: Get "http://10.42.0.122:8080/": context deadline exceeded (Client.Timeout exceeded while awaiting headers)`
- `09:01:50 Warning Unhealthy x2: Readiness probe failed: Get "http://10.42.0.122:8080/": dial tcp 10.42.0.122:8080: connect: connection refused`
- `"readiness_probe": {"timeout_s": 1, "http_get": "path / port 8080"}`
- `"command": ["python", "-c", "import http.server, time\nclass Handler(http.server.BaseHTTPRequestHandler):\n def do_GET(self):\n time.sleep(3)\n self.send_response(200)\n self.end_headers()\n self.wfile.write(b\"ok\")\nprint(\"search-api listening on 8080\", flush=True)\nhttp.server.ThreadingHTTPServer((\"\", 8080), Handler).serve_forever()\n"]`

## A12

**Answer key:** App crashes on start because its config file /etc/inventory/config.yaml does not exist (nothing is mounted there)  
**Key evidence:** FileNotFoundError, /etc/inventory/config.yaml

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "inventory-sync-6ff4f6cbcd-5gn6p", "container": "sync"}`

**Diagnosis root cause:** The container's command tries to read the file '/etc/inventory/config.yaml' which does not exist, causing a FileNotFoundError and exit code 1.

**Evidence quotes:**
- `"exit_code": 1`
- `"command": ["python", "-c", "print('inventory-sync starting'); cfg = open('/etc/inventory/config.yaml').read()"]`
- `FileNotFoundError: [Errno 2] No such file or directory: '/etc/inventory/config.yaml'`

## A13

**Answer key:** App crashes on start because its config file /etc/inventory/config.yaml does not exist (nothing is mounted there)  
**Key evidence:** FileNotFoundError, /etc/inventory/config.yaml

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "inventory-sync-6ff4f6cbcd-5gn6p", "container": "sync"}`

**Diagnosis root cause:** The container's command tries to read the file '/etc/inventory/config.yaml' which does not exist, causing a FileNotFoundError and exit code 1.

**Evidence quotes:**
- `"command": ["python", "-c", "print('inventory-sync starting'); cfg = open('/etc/inventory/config.yaml').read()"]`
- `"exit_code": 1`
- `FileNotFoundError: [Errno 2] No such file or directory: '/etc/inventory/config.yaml'`
- `inventory-sync-6ff4f6cbcd-5gn6p ready=0/1 status=Running restarts=6`

## A14

**Answer key:** Readiness probe checks /healthz, which nginx does not serve (404), so pods never become Ready  
**Key evidence:** readiness probe failed, 404

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "storefront"}`

**Diagnosis root cause:** The readiness probes are failing because the application inside the pods is not serving the /healthz endpoint or not listening on port 80 as expected, causing HTTP 404 and connection refused errors.

**Evidence quotes:**
- `08:56:30 Warning Unhealthy x24: Readiness probe failed: HTTP probe failed with statuscode: 404`
- `08:56:30 Warning Unhealthy x1: Readiness probe failed: Get "http://10.42.0.117:80/healthz": dial tcp 10.42.0.117:80: connect: connection refused`
- `"readiness_probe": {"http_get": "path /healthz port 80"}`
- `storefront-678789dcb9-kb2nf ready=0/1 status=Running restarts=0`

## A15

**Answer key:** Deployment references Secret ledger-db (key password), which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, ledger-db

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "ledger-66f458c5cc-jgl4z", "container": "ledger"}`

**Diagnosis root cause:** The container 'ledger' cannot start because the secret 'ledger-db' required for the environment variable 'DB_PASSWORD' is missing.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError", "message": "secret \"ledger-db\" not found"}`
- `"env": [{"name": "DB_PASSWORD", "from_secret": "ledger-db/password"}]`

## A16

**Answer key:** App crashes on start because env var PORT is set to "eighty", which int() cannot parse  
**Key evidence:** ValueError, PORT

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "billing-api-5bd7c555f5-zwnb8", "container": "api"}`

**Diagnosis root cause:** The environment variable PORT is set to the string 'eighty', which causes a ValueError when the container command tries to convert it to an integer.

**Evidence quotes:**
- `"env": [ { "name": "PORT", "value": "eighty" } ]`
- `"last_state": { "terminated": "Error", "exit_code": 1 }`
- `ValueError: invalid literal for int() with base 10: 'eighty'`
- `billing-api starting`

## A17

**Answer key:** Memory grows steadily (the app keeps about 10 MiB more every second) until the container passes its 128Mi limit and is OOMKilled; a leak, so raising the limit only delays the next kill  
**Key evidence:** OOMKilled, 128Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "image-resizer-7f4f94c99d-5vkvj", "container": "resizer"}`

**Diagnosis root cause:** The resizer container repeatedly allocates 10MiB buffers, causing memory usage to grow beyond its 128Mi memory limit and triggering OOMKilled with exit code 137.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137`
- `"limits": {"memory": "128Mi"}`
- `resize cache holds 120 MiB`
- `"restart_count": 3`
- `Back-off restarting failed container resizer`

## A18

**Answer key:** Deployment references ConfigMap key PAYMENT_GATEWAY_URL, which does not exist  
**Key evidence:** CreateContainerConfigError, PAYMENT_GATEWAY_URL

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "payments-7cd9b55dff-wndsk", "container": "payments"}`

**Diagnosis root cause:** The container 'payments' cannot start because the key 'PAYMENT_GATEWAY_URL' is missing from the ConfigMap 'scenarios/payments-config'.

**Evidence quotes:**
- `"message": "couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config"`
- `Warning Failed x10: Error: couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config`
- `payments-7cd9b55dff-wndsk ready=0/1 status=CreateContainerConfigError`

## A19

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

## A20

**Answer key:** The log-shipper sidecar needs more memory than its 32Mi limit and is OOMKilled; the gateway container is healthy  
**Key evidence:** OOMKilled, log-shipper, 32Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "api-gateway-67c88d79bb-qjzs9", "container": "log-shipper"}`

**Diagnosis root cause:** The log-shipper container requests 100M memory via the stress command but has a memory limit of only 32Mi, causing it to be OOMKilled.

**Evidence quotes:**
- `"args": ["--vm", "1", "--vm-bytes", "100M", "--vm-hang", "1"]`
- `"limits": {"memory": "32Mi"}`
- `"state": {"terminated": "OOMKilled", "exit_code": 137}`
- `Warning BackOff x4: Back-off restarting failed container log-shipper in pod api-gateway-67c88d79bb-qjzs9_scenarios(2ba50495-4b6d-4c9f-bb58-ca823c66d3ff)`
- `stress: info: [1] dispatching hogs: 0 cpu, 0 io, 1 vm, 0 hdd`

## A21

**Answer key:** App crashes on start because env var PORT is set to "eighty", which int() cannot parse  
**Key evidence:** ValueError, PORT

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "billing-api-5bd7c555f5-zwnb8", "container": "api"}`

**Diagnosis root cause:** The environment variable PORT is set to the string "eighty", which is not a valid integer, causing the Python startup command to fail with exit code 1.

**Evidence quotes:**
- `"command": ["python", "-c", "import os; print('billing-api starting'); port = int(os.environ['PORT'])"]`
- `"env": [{"name": "PORT", "value": "eighty"}]`
- `"last_state": {"terminated": "Error", "exit_code": 1}`
- `billing-api-5bd7c555f5-zwnb8 ready=0/1 status=CrashLoopBackOff restarts=5`

## A22

**Answer key:** App crashes on start because env var DATABASE_URL is missing  
**Key evidence:** KeyError, DATABASE_URL

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "orders-api-856b4956b4-wnqbs", "container": "api"}`

**Diagnosis root cause:** The container's command tries to access the environment variable 'DATABASE_URL', which is not set in the pod's container environment.

**Evidence quotes:**
- `"env": [],`
- `"env_from": []`
- `KeyError: 'DATABASE_URL'`
- `"command": ["python", "-c", "import os; print('starting orders-api'); url = os.environ['DATABASE_URL']"]`

## A23

**Answer key:** App crashes on start because its config file /etc/inventory/config.yaml does not exist (nothing is mounted there)  
**Key evidence:** FileNotFoundError, /etc/inventory/config.yaml

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "inventory-sync-6ff4f6cbcd-5gn6p", "container": "sync"}`

**Diagnosis root cause:** The container's command tries to read the file '/etc/inventory/config.yaml' which does not exist, causing a FileNotFoundError and the container to exit with code 1.

**Evidence quotes:**
- `"command": ["python", "-c", "print('inventory-sync starting'); cfg = open('/etc/inventory/config.yaml').read()"]`
- `"exit_code": 1`
- `FileNotFoundError: [Errno 2] No such file or directory: '/etc/inventory/config.yaml'`

## A24

**Answer key:** Readiness probe checks /healthz, which nginx does not serve (404), so pods never become Ready  
**Key evidence:** readiness probe failed, 404

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "storefront"}`

**Diagnosis root cause:** The readiness probe is configured to check the /healthz endpoint on port 80, but the nginx:1.27-alpine container does not serve this endpoint, resulting in HTTP 404 errors and connection refused errors.

**Evidence quotes:**
- `08:56:30 Warning Unhealthy x24: Readiness probe failed: HTTP probe failed with statuscode: 404`
- `08:56:30 Warning Unhealthy x1: Readiness probe failed: Get "http://10.42.0.117:80/healthz": dial tcp 10.42.0.117:80: connect: connection refused`
- `"readiness_probe": {"http_get": "path /healthz port 80"}`
- `deployment storefront: desired=2 ready=0 available=0 updated=2`

## A25

**Answer key:** Memory grows steadily (the app keeps about 10 MiB more every second) until the container passes its 128Mi limit and is OOMKilled; a leak, so raising the limit only delays the next kill  
**Key evidence:** OOMKilled, 128Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "image-resizer-7f4f94c99d-5vkvj", "container": "resizer"}`

**Diagnosis root cause:** The container 'resizer' needs more memory than its 128Mi limit due to continuous allocation of 10 MiB buffers, causing it to be OOMKilled.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137`
- `"limits": {"memory": "128Mi"}`
- `resize cache holds 120 MiB`
- `Back-off restarting failed container resizer`

## A26

**Answer key:** Deployment references Secret ledger-db (key password), which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, ledger-db

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "ledger-66f458c5cc-jgl4z", "container": "ledger"}`

**Diagnosis root cause:** The container cannot start because the secret "ledger-db" referenced by the environment variable DB_PASSWORD is missing.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError", "message": "secret \"ledger-db\" not found"}`
- `"env": [{"name": "DB_PASSWORD", "from_secret": "ledger-db/password"}]`
- `ledger-66f458c5cc-jgl4z ready=0/1 status=CreateContainerConfigError restarts=0 age=1m`

## A27

**Answer key:** Deployment references Secret ledger-db (key password), which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, ledger-db

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "ledger-66f458c5cc-jgl4z", "container": "ledger"}`

**Diagnosis root cause:** The container 'ledger' cannot start because the secret 'ledger-db' referenced for the environment variable DB_PASSWORD is missing.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError","message": "secret \"ledger-db\" not found"}`
- `"env": [{"name": "DB_PASSWORD","from_secret": "ledger-db/password"}]`
- `08:54:09 Warning Failed x9: Error: secret "ledger-db" not found`

## A28

**Answer key:** Readiness probe checks port 8080, but nginx listens on 80 (connection refused), so pods never become Ready  
**Key evidence:** readiness probe failed, 8080

**Alert:** `{"alertname": "DeploymentReplicasUnavailable", "namespace": "scenarios", "deployment": "catalog"}`

**Diagnosis root cause:** The readiness probes for the 'catalog' deployment pods are failing because the containers are not serving HTTP on port 8080, causing connection refused errors.

**Evidence quotes:**
- `08:59:51 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.119:8080/": dial tcp 10.42.0.119:8080: connect: connection refused`
- `08:59:49 Warning Unhealthy x25: Readiness probe failed: Get "http://10.42.0.120:8080/": dial tcp 10.42.0.120:8080: connect: connection refused`
- `"readiness_probe": {"http_get": "path / port 8080"}`
- `deployment catalog: desired=2 ready=0 available=0 updated=2`

## A29

**Answer key:** Container needs more memory than its 64Mi limit and is OOMKilled  
**Key evidence:** OOMKilled, 64Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "report-worker-7b4c79f899-s58gl", "container": "worker"}`

**Diagnosis root cause:** The worker container runs the stress command requesting 150M memory (--vm-bytes 150M) which exceeds its Kubernetes memory limit of 64Mi, causing it to be OOMKilled.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137`
- `"limits": { "memory": "64Mi" }`
- `"args": ["--vm-bytes", "150M"]`
- `Back-off restarting failed container worker`
- `stress: info: [1] dispatching hogs: 0 cpu, 0 io, 1 vm, 0 hdd`

## A30

**Answer key:** App crashes on start because env var PORT is set to "eighty", which int() cannot parse  
**Key evidence:** ValueError, PORT

**Alert:** `{"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "billing-api-5bd7c555f5-zwnb8", "container": "api"}`

**Diagnosis root cause:** The environment variable PORT is set to the string "eighty" instead of a numeric port value, causing the Python command to fail when it tries to convert it to an integer.

**Evidence quotes:**
- `"command": ["python", "-c", "import os; print('billing-api starting'); port = int(os.environ['PORT'])"]`
- `"env": [{"name": "PORT", "value": "eighty"}]`
- `"last_state": {"terminated": "Error", "exit_code": 1}`
- `billing-api-5bd7c555f5-zwnb8 ready=0/1 status=CrashLoopBackOff restarts=5 age=4m`

## A31

**Answer key:** Deployment references ConfigMap key PAYMENT_GATEWAY_URL, which does not exist  
**Key evidence:** CreateContainerConfigError, PAYMENT_GATEWAY_URL

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "payments-7cd9b55dff-wndsk", "container": "payments"}`

**Diagnosis root cause:** The container 'payments' cannot start because the key 'PAYMENT_GATEWAY_URL' is missing from the ConfigMap 'scenarios/payments-config'.

**Evidence quotes:**
- `"message": "couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config"`
- `"state": {"waiting": "CreateContainerConfigError"}`
- `"env": [{"name": "GATEWAY_URL","from_configmap": "payments-config/PAYMENT_GATEWAY_URL"}]`
- `payments-7cd9b55dff-wndsk ready=0/1 status=CreateContainerConfigError`

## A32

**Answer key:** Deployment references ConfigMap notifications-config, which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, notifications-config

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "notifications-74d6bd45cc-82c8r", "container": "notifier"}`

**Diagnosis root cause:** The container 'notifier' cannot start because the ConfigMap 'notifications-config' is missing, which is required for the environment variable 'SMTP_HOST'.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError", "message": "configmap \"notifications-config\" not found"}`
- `"env": [{"name": "SMTP_HOST", "from_configmap": "notifications-config/SMTP_HOST"}]`
- `notifications-74d6bd45cc-82c8r ready=0/1 status=CreateContainerConfigError`

## A33

**Answer key:** Container needs more memory than its 64Mi limit and is OOMKilled  
**Key evidence:** OOMKilled, 64Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "report-worker-7b4c79f899-s58gl", "container": "worker"}`

**Diagnosis root cause:** The worker container runs a stress command allocating 150M memory, which exceeds its 64Mi memory limit, causing it to be OOMKilled.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137, "limits": {"memory": "64Mi"}`
- `Back-off restarting failed container worker`
- `"args": ["--vm", "1", "--vm-bytes", "150M"]`
- `"restart_count": 3`

## A34

**Answer key:** Deployment references ConfigMap key PAYMENT_GATEWAY_URL, which does not exist  
**Key evidence:** CreateContainerConfigError, PAYMENT_GATEWAY_URL

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "payments-7cd9b55dff-wndsk", "container": "payments"}`

**Diagnosis root cause:** The container 'payments' cannot start because the key 'PAYMENT_GATEWAY_URL' is missing from the ConfigMap 'scenarios/payments-config'.

**Evidence quotes:**
- `couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config`
- `Error: couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config`

## A35

**Answer key:** Deployment references ConfigMap notifications-config, which does not exist in the namespace  
**Key evidence:** CreateContainerConfigError, notifications-config

**Alert:** `{"alertname": "ContainerConfigError", "namespace": "scenarios", "pod": "notifications-74d6bd45cc-82c8r", "container": "notifier"}`

**Diagnosis root cause:** The container 'notifier' cannot start because the ConfigMap 'notifications-config' is missing, which is required for the environment variable 'SMTP_HOST'.

**Evidence quotes:**
- `"state": {"waiting": "CreateContainerConfigError", "message": "configmap \"notifications-config\" not found"}`
- `"env": [{"name": "SMTP_HOST", "from_configmap": "notifications-config/SMTP_HOST", "optional": null}]`
- `notifications-74d6bd45cc-82c8r ready=0/1 status=CreateContainerConfigError restarts=0 age=1m`

## A36

**Answer key:** Memory grows steadily (the app keeps about 10 MiB more every second) until the container passes its 128Mi limit and is OOMKilled; a leak, so raising the limit only delays the next kill  
**Key evidence:** OOMKilled, 128Mi

**Alert:** `{"alertname": "PodOOMKilled", "namespace": "scenarios", "pod": "image-resizer-7f4f94c99d-5vkvj", "container": "resizer"}`

**Diagnosis root cause:** The container 'resizer' continuously appends 10 MiB buffers, causing memory usage to exceed its 128Mi limit and triggering OOMKilled with exit code 137.

**Evidence quotes:**
- `"terminated": "OOMKilled", "exit_code": 137`
- `"limits": {"memory": "128Mi"}`
- `resize cache holds 120 MiB`
- `"restart_count": 3`
- `Back-off restarting failed container resizer`
