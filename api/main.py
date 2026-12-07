"""HTTP API for the triage agent.

POST /alerts                  Alertmanager webhook: starts one run per new firing alert;
                              skipped alerts come back as {"thread_id", "reason"}
GET  /runs/{thread_id}        status, current node, diagnosis, proposed action, pending approval
POST /runs/{thread_id}/approve  resume a paused run (header X-Approval-Token)
POST /runs/{thread_id}/reject   same, with approved=False
GET  /healthz                 liveness

Run as ONE uvicorn worker: the set of running threads lives in this process.
Blocking endpoints are plain `def`, so FastAPI runs them in its threadpool and the event
loop stays free for incoming alerts.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from agent import config  # noqa: F401  loads .env before anything reads the environment
from agent.runs import RunConflict, RunNotFound

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("triage.api")

RECORDINGS = Path("recordings")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: check the token, open the pool, set up the checkpointer, build the graph.
    Shutdown: flush Langfuse and close the pool."""
    from agent.graph import build_graph
    from agent.runs import RunService
    from agent.store import make_checkpointer, open_pool, threads_for_fingerprint
    from agent.tracing import flush

    token = os.getenv("APPROVAL_TOKEN", "")
    if not token:
        raise RuntimeError("APPROVAL_TOKEN is not set; see .env.example")
    pool = open_pool()
    try:
        app.state.runs = RunService(
            build_graph(make_checkpointer(pool)),
            find_threads=lambda fingerprint: threads_for_fingerprint(pool, fingerprint),
        )
        app.state.approval_token = token
        log.info("ready: Postgres checkpointer set up, graph built")
        yield
    finally:
        flush()
        pool.close()  # a run still mid-gather fails here; after restart it shows "stopped"


app = FastAPI(title="k8s-triage-agent", lifespan=lifespan)


class DecisionBody(BaseModel):
    by: str = Field(min_length=1)
    comment: str = ""


def _check_token(request: Request, token: str | None) -> None:
    expected = request.app.state.approval_token
    # compare_digest takes the same time whether the first or last character differs
    if not token or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="missing or wrong X-Approval-Token")


def _record(payload: dict) -> None:
    RECORDINGS.mkdir(exist_ok=True)
    name = payload.get("commonLabels", {}).get("alertname", "unknown")
    path = RECORDINGS / f"{name}-{payload.get('status', 'unknown')}-{int(time.time())}.json"
    path.write_text(json.dumps(payload, indent=2))
    log.info("recorded %s", path)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/alerts")
def alerts(payload: dict, request: Request):
    if os.getenv("RECORD_ALERTS") == "1":
        _record(payload)
    runs = request.app.state.runs
    started, skipped, ignored = [], [], 0
    for alert in payload.get("alerts", []):
        if alert.get("status") != "firing":
            ignored += 1                        # resolved: nothing to triage
            continue
        thread_id, ok, reason = runs.start(alert)
        if ok:
            started.append(thread_id)
        else:
            skipped.append({"thread_id": thread_id, "reason": reason})
            log.info("skip %s: %s", thread_id, reason)
    log.info("alerts: started=%s skipped=%d ignored=%d", started, len(skipped), ignored)
    return {"started": started, "skipped": skipped, "ignored": ignored}


@app.get("/runs/{thread_id}")
def get_run(thread_id: str, request: Request):
    try:
        return request.app.state.runs.status(thread_id)
    except RunNotFound:
        raise HTTPException(status_code=404, detail="run not found")


def _decide(thread_id: str, approved: bool, body: DecisionBody, request: Request,
            token: str | None) -> dict:
    _check_token(request, token)
    decision = {"approved": approved, "by": body.by, "comment": body.comment}
    try:
        return request.app.state.runs.resume(thread_id, decision)
    except RunNotFound:
        raise HTTPException(status_code=404, detail="run not found")
    except RunConflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/runs/{thread_id}/approve")
def approve(thread_id: str, body: DecisionBody, request: Request,
            x_approval_token: str | None = Header(default=None)):
    return _decide(thread_id, True, body, request, x_approval_token)


@app.post("/runs/{thread_id}/reject")
def reject(thread_id: str, body: DecisionBody, request: Request,
           x_approval_token: str | None = Header(default=None)):
    return _decide(thread_id, False, body, request, x_approval_token)
