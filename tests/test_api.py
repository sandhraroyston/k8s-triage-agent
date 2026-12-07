"""HTTP layer tests: FastAPI TestClient with a stub run service. No model calls, no
Postgres, no cluster. TestClient is used without `with`, so the lifespan (pool, graph)
never runs; the fixture puts the stub and a test token on app.state instead.
The run logic itself (real graph, interrupts, dedupe) is tested in test_runs.py."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from agent.graph import thread_id_for
from agent.runs import RunConflict, RunNotFound
from api.main import app

TOKEN = "test-token"
WAITING, BUSY, DONE = "t-waiting", "t-busy", "t-done"


class StubRuns:
    """Same interface as RunService, with canned threads."""

    def __init__(self) -> None:
        self.started: set[str] = set()
        self.resumed: list[tuple[str, dict]] = []

    def start(self, alert: dict) -> tuple[str, bool, str | None]:
        tid = thread_id_for(alert)
        if alert["fingerprint"] == "flap":
            return tid, False, "open run flap-2026-12-07T09:55:00Z"
        if tid in self.started:
            return tid, False, "already stored"
        self.started.add(tid)
        return tid, True, None

    def status(self, thread_id: str) -> dict:
        if thread_id == WAITING:
            return {"thread_id": thread_id, "status": "awaiting_approval"}
        if thread_id in self.started:
            return {"thread_id": thread_id, "status": "running"}
        raise RunNotFound(thread_id)

    def resume(self, thread_id: str, decision: dict) -> dict:
        if thread_id == BUSY:
            raise RunConflict("run is busy (running or being resumed)")
        if thread_id == DONE:
            raise RunConflict("run is not waiting for approval")
        if thread_id != WAITING:
            raise RunNotFound(thread_id)
        self.resumed.append((thread_id, decision))
        return {"thread_id": thread_id,
                "status": "approved" if decision["approved"] else "escalated",
                "decision": decision}


def alert(fp: str, status: str = "firing") -> dict:
    return {"status": status, "fingerprint": fp, "startsAt": "2026-12-07T10:00:00Z",
            "labels": {"alertname": "PodCrashLooping", "namespace": "scenarios"}}


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.delenv("RECORD_ALERTS", raising=False)
    s = StubRuns()
    app.state.runs = s
    app.state.approval_token = TOKEN
    return s


@pytest.fixture
def client(stub):
    return TestClient(app)


def decide(client, thread_id, verb="approve", token=TOKEN, body=None):
    headers = {"X-Approval-Token": token} if token is not None else {}
    return client.post(f"/runs/{thread_id}/{verb}", headers=headers,
                       json={"by": "tester"} if body is None else body)


# ---------- /healthz and /alerts ----------

def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_firing_starts_and_resolved_is_ignored(client):
    r = client.post("/alerts", json={"alerts": [alert("f1"), alert("f2", "resolved")]})
    assert r.status_code == 200
    assert r.json() == {"started": ["f1-2026-12-07T10:00:00Z"], "skipped": [], "ignored": 1}


def test_resolved_only_payload_starts_nothing(client, stub):
    r = client.post("/alerts", json={"status": "resolved", "alerts": [alert("f3", "resolved")]})
    assert r.json() == {"started": [], "skipped": [], "ignored": 1}
    assert stub.started == set()


def test_duplicate_post_is_skipped(client):
    payload = {"alerts": [alert("f4")]}
    assert client.post("/alerts", json=payload).json()["started"] == ["f4-2026-12-07T10:00:00Z"]
    second = client.post("/alerts", json=payload).json()
    assert second == {"started": [], "ignored": 0, "skipped": [
        {"thread_id": "f4-2026-12-07T10:00:00Z", "reason": "already stored"}]}


def test_skip_reason_per_alert(client):
    r = client.post("/alerts", json={"alerts": [alert("flap"), alert("f8")]}).json()
    assert r["started"] == ["f8-2026-12-07T10:00:00Z"]
    assert r["skipped"] == [{"thread_id": "flap-2026-12-07T10:00:00Z",
                             "reason": "open run flap-2026-12-07T09:55:00Z"}]


def test_record_alerts_switch(client, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)                     # recordings/ is relative to the cwd
    client.post("/alerts", json={"alerts": [alert("f5")]})
    assert not (tmp_path / "recordings").exists()   # off by default
    monkeypatch.setenv("RECORD_ALERTS", "1")
    payload = {"status": "firing", "commonLabels": {"alertname": "PodCrashLooping"},
               "alerts": [alert("f6")]}
    client.post("/alerts", json=payload)
    files = list((tmp_path / "recordings").glob("PodCrashLooping-firing-*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text()) == payload


# ---------- /runs ----------

def test_get_run(client):
    assert client.get(f"/runs/{WAITING}").json()["status"] == "awaiting_approval"
    assert client.get("/runs/nope").status_code == 404


def test_thread_id_with_colons_in_path(client):
    tid = thread_id_for(alert("f7"))                # contains ':' from startsAt
    client.post("/alerts", json={"alerts": [alert("f7")]})
    assert ":" in tid
    r = client.get(f"/runs/{tid}")
    assert r.status_code == 200 and r.json()["thread_id"] == tid   # decoded back intact


@pytest.mark.parametrize("token", [None, "", "wrong", TOKEN + "x"])
def test_bad_token_is_401_and_never_resumes(client, stub, token):
    r = decide(client, WAITING, token=token)
    assert r.status_code == 401
    assert stub.resumed == []


def test_token_checked_before_run_lookup(client):
    assert decide(client, "nope", token="wrong").status_code == 401   # not 404


def test_approve_passes_decision(client, stub):
    r = decide(client, WAITING, body={"by": "tester", "comment": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert stub.resumed == [(WAITING, {"approved": True, "by": "tester", "comment": "ok"})]


def test_reject_passes_decision(client, stub):
    r = decide(client, WAITING, verb="reject")
    assert r.status_code == 200 and r.json()["status"] == "escalated"
    assert stub.resumed == [(WAITING, {"approved": False, "by": "tester", "comment": ""})]


@pytest.mark.parametrize("thread_id, detail", [
    (BUSY, "run is busy (running or being resumed)"),
    (DONE, "run is not waiting for approval"),
])
def test_conflicts_are_409(client, thread_id, detail):
    r = decide(client, thread_id)
    assert r.status_code == 409 and r.json()["detail"] == detail


def test_unknown_run_is_404(client):
    assert decide(client, "nope").status_code == 404


@pytest.mark.parametrize("body", [{}, {"by": ""}, {"comment": "no name"}])
def test_decision_needs_by(client, stub, body):
    assert decide(client, WAITING, body=body).status_code == 422
    assert stub.resumed == []
