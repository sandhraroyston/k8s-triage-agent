from fastapi import FastAPI, Request
import json, time, pathlib

app = FastAPI(title="k8s-triage-agent")
OUT = pathlib.Path("recordings")

@app.get("/healthz")
def healthz():
    return {"status": "ok"}

#@app.post("/alerts")
#async def alerts(request: Request):
 #   payload = await request.json()
 #   for alert in payload.get("alerts", []):
 #       print(alert.get("status"), alert.get("labels", {}).get("alertname"))
 #   return {"received": len(payload.get("alerts", []))}

@app.post("/alerts")
async def alerts(request: Request):
    payload = await request.json()
    OUT.mkdir(exist_ok=True)
    name = payload.get("commonLabels", {}).get("alertname", "unknown")
    status = payload.get("status", "unknown")
    path = OUT / f"{name}-{status}-{int(time.time())}.json"
    path.write_text(json.dumps(payload, indent=2))
    print(f"saved {path}")
    return {"received": len(payload.get("alerts", []))}
