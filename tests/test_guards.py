from agent.guards import (ALL_BLOCKED, NONE_PROPOSED, escalation_reason, grounding_score, sanitize_action,
                          should_run_tools)

ALLOWED = {"scenarios"}


def test_tool_cap():
    assert should_run_tools(1, 0, 8)
    assert should_run_tools(2, 6, 8)        # exactly fills the budget
    assert not should_run_tools(3, 6, 8)    # would go over
    assert not should_run_tools(0, 0, 8)    # model asked for nothing


def test_grounding_counts_only_real_quotes():
    outputs = ["Last State: Terminated\n  Reason:   OOMKilled\n  Exit Code: 137", "limits: memory=64Mi"]
    quotes = ["Reason: OOMKilled", "memory=64Mi", "process used 900Mi"]  # last one is invented
    assert grounding_score(quotes, outputs) == 0.67


def test_grounding_allows_ellipsis():
    outputs = ["Readiness probe failed: HTTP probe failed with statuscode: 404"]
    assert grounding_score(["Readiness probe failed: ... statuscode: 404"], outputs) == 1.0
    assert grounding_score([], outputs) == 0.0


def test_sanitize_keeps_safe_namespaced_commands():
    action = {
        "kind": "increase_memory_limit", "namespace": "scenarios", "deployment": "report-worker",
        "commands": [
            "kubectl set resources deployment/report-worker -n scenarios --limits=memory=256Mi",
            "kubectl delete pod report-worker-abc -n scenarios",     # delete: dropped
            "kubectl get secret db -n scenarios -o yaml",           # secrets: dropped
            "kubectl rollout restart deployment/report-worker",     # no namespace: dropped
            "rm -rf /",                                             # not kubectl: dropped
        ],
    }
    out = sanitize_action(action, ALLOWED)
    assert out["commands"] == [action["commands"][0]]
    assert len(out["dropped_commands"]) == 4
    assert out["kind"] == "increase_memory_limit"


def test_sanitize_blocks_other_namespaces():
    out = sanitize_action({"kind": "restart", "namespace": "kube-system", "deployment": "coredns",
                           "commands": ["kubectl rollout restart deploy/coredns -n kube-system"]}, ALLOWED)
    assert out["kind"] == "none"
    assert out["commands"] == []


def test_escalation_rules():
    good = {"diagnosis": {"category": "oom", "confidence": 0.9},
            "action": {"kind": "increase_memory_limit"}, "grounding": 1.0}
    assert escalation_reason(good, 0.6, 0.5) is None
    assert "confidence" in escalation_reason({**good, "diagnosis": {"category": "oom", "confidence": 0.4}}, 0.6, 0.5)
    assert "evidence" in escalation_reason({**good, "grounding": 0.2}, 0.6, 0.5)
    assert "no safe fix" in escalation_reason({**good, "action": {"kind": "none"}}, 0.6, 0.5)
    assert "rejected" in escalation_reason({**good, "decision": {"approved": False, "by": "me"}}, 0.6, 0.5)


def test_grounding_ignores_json_punctuation():
    outputs = ['{"pod": "orders-api-1", "exit_code": 1, "command": ["python", "-c", "import os"]}']
    assert grounding_score(["exit_code: 1", 'command: python -c "import os"'], outputs) == 1.0
    assert grounding_score(["exit_code: 137"], outputs) == 0.0   # different number: not found

def test_sanitize_blocks_shell_chaining():
    cmds = [
        "kubectl create configmap payments-config --from-literal=K=<value> -n scenarios --dry-run=client -o yaml | kubectl apply -f -",
        "kubectl get pods -n scenarios; rm -rf /",
        "kubectl get pods -n scenarios && kubectl delete ns scenarios",
        "kubectl annotate deploy/x -n scenarios note=$(cat /etc/passwd)",
        """kubectl patch configmap payments-config -n scenarios --type merge -p '{"data":{"PAYMENT_GATEWAY_URL":"<url>"}}'""",
    ]
    out = sanitize_action({"kind": "fix_configmap", "namespace": "scenarios", "deployment": "payments",
                           "commands": cmds}, ALLOWED)
    assert out["commands"] == [cmds[4]]          # only the safe patch survives
    assert len(out["dropped_commands"]) == 4


def test_sanitize_all_commands_dropped_means_no_fix():
    # config-03: the only fixes for a missing Secret need `secret` commands, which are blocked
    action = {"kind": "fix_env_var", "namespace": "scenarios", "deployment": "ledger",
              "commands": ["kubectl create secret generic ledger-db --from-literal=password=<value> -n scenarios",
                           "kubectl get secret ledger-db -n scenarios"]}
    out = sanitize_action(action, ALLOWED)
    assert out["kind"] == "none"
    assert out["commands"] == []
    assert len(out["dropped_commands"]) == 2
    assert out["guard_notes"] == [ALL_BLOCKED]
    state = {"diagnosis": {"category": "config", "confidence": 0.9}, "action": out, "grounding": 1.0}
    # escalates, never reaches approval, and says why
    assert escalation_reason(state, 0.6, 0.5) == f"no safe fix to propose: {ALL_BLOCKED}"


def test_sanitize_no_command_proposed_means_no_fix():
    # a fix kind with an empty command list: nothing was dropped, but nothing is left to run either
    for commands in ([], None):
        action = {"kind": "fix_probe", "namespace": "scenarios", "deployment": "catalog", "commands": commands}
        out = sanitize_action(action, ALLOWED)
        assert out["kind"] == "none"
        assert out["commands"] == []
        assert "dropped_commands" not in out
        assert out["guard_notes"] == [NONE_PROPOSED]
        state = {"diagnosis": {"category": "readiness", "confidence": 0.9}, "action": out, "grounding": 1.0}
        assert escalation_reason(state, 0.6, 0.5) == f"no safe fix to propose: {NONE_PROPOSED}"


def test_model_choosing_none_keeps_plain_reason():
    # config-03 in Phase 7: the model itself proposed kind "none" with no commands
    out = sanitize_action({"kind": "none", "namespace": "scenarios", "deployment": "ledger", "commands": []}, ALLOWED)
    assert "guard_notes" not in out
    state = {"diagnosis": {"category": "config", "confidence": 0.95}, "action": out, "grounding": 1.0}
    assert escalation_reason(state, 0.6, 0.5) == "no safe fix to propose"


def test_sanitize_keeps_kind_when_one_command_survives():
    action = {"kind": "fix_env_var", "namespace": "scenarios", "deployment": "ledger",
              "commands": ["kubectl create secret generic ledger-db --from-literal=password=<value> -n scenarios",
                           "kubectl rollout restart deployment/ledger -n scenarios"]}
    out = sanitize_action(action, ALLOWED)
    assert out["kind"] == "fix_env_var"
    assert out["commands"] == [action["commands"][1]]
    assert "guard_notes" not in out
    state = {"diagnosis": {"category": "config", "confidence": 0.9}, "action": out, "grounding": 1.0}
    assert escalation_reason(state, 0.6, 0.5) is None   # one kept command: still reaches approval
