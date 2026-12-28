import pytest
from src.github_gate.reconcile import (
    AuthoritativeReconciler,
    CheckRunSnapshot,
    GatePolicy,
    GateState,
    PullRequestSnapshot,
    SQLiteGateStateStore,
)

REPO_ID = 1108277770
HEAD = "a" * 40
BASE = "b" * 40
POLICY = GatePolicy(
    "JasonNguyen1205/feyes",
    REPO_ID,
    11,
    "main",
    "feature/issue-2-opposite-roi-check",
    77,
    ("server-regression", "client-regression"),
)


def pr(**changes):
    values = {
        "repository_id": REPO_ID,
        "number": 11,
        "state": "open",
        "merged": False,
        "base_ref": "main",
        "base_sha": BASE,
        "head_ref": POLICY.head_ref,
        "head_sha": HEAD,
    }
    values.update(changes)
    return PullRequestSnapshot(**values)


def check(name, **changes):
    values = {
        "name": name,
        "head_sha": HEAD,
        "status": "completed",
        "conclusion": "success",
        "app_id": 77,
    }
    values.update(changes)
    return CheckRunSnapshot(**values)


class FakeGitHub:
    def __init__(self, prs=None, checks=None):
        self.prs = list(prs or [pr(), pr()])
        self.checks = list(
            checks or [check("server-regression"), check("client-regression")]
        )
        self.calls = []

    def get_pull_request(self, repository, number):
        self.calls.append(("pr", repository, number))
        return self.prs.pop(0) if len(self.prs) > 1 else self.prs[0]

    def list_check_runs(self, repository, head_sha):
        self.calls.append(("checks", repository, head_sha))
        assert head_sha == HEAD
        return self.checks


@pytest.fixture
def store(tmp_path):
    return SQLiteGateStateStore(str(tmp_path / "gate-state.sqlite3"))


def reconcile(store, client):
    return AuthoritativeReconciler(client, store, POLICY).reconcile()


def test_all_trusted_successful_checks_for_exact_sha_pass(store):
    state = reconcile(store, FakeGitHub())
    assert state.state == "PASS" and state.version == 1
    assert state.head_sha == HEAD and state.base_sha == BASE


def test_missing_required_check_is_pending(store):
    state = reconcile(store, FakeGitHub(checks=[check("server-regression")]))
    assert state.state == "PENDING"
    assert "client-regression" in state.reason


@pytest.mark.parametrize(
    "conclusion",
    ["failure", "timed_out", "cancelled", "action_required", "neutral", "skipped"],
)
def test_non_success_terminal_required_check_never_passes(store, conclusion):
    state = reconcile(
        store,
        FakeGitHub(
            checks=[
                check("server-regression", conclusion=conclusion),
                check("client-regression"),
            ]
        ),
    )
    assert state.state == "FAIL"


def test_in_progress_required_check_is_pending(store):
    state = reconcile(
        store,
        FakeGitHub(
            checks=[
                check("server-regression", status="in_progress", conclusion=None),
                check("client-regression"),
            ]
        ),
    )
    assert state.state == "PENDING"


def test_untrusted_app_check_cannot_satisfy_required_check(store):
    state = reconcile(
        store,
        FakeGitHub(
            checks=[check("server-regression", app_id=999), check("client-regression")]
        ),
    )
    assert state.state == "PENDING"
    assert "server-regression" in state.reason


def test_check_run_for_other_sha_is_ignored(store):
    state = reconcile(
        store,
        FakeGitHub(
            checks=[
                check("server-regression", head_sha="c" * 40),
                check("client-regression"),
            ]
        ),
    )
    assert state.state == "PENDING"


@pytest.mark.parametrize(
    "changes",
    [
        {"head_sha": "c" * 40},
        {"base_sha": "d" * 40},
        {"state": "closed"},
    ],
)
def test_pr_change_during_check_aggregation_is_stale(store, changes):
    state = reconcile(store, FakeGitHub(prs=[pr(), pr(**changes)]))
    assert state.state == "STALE"
    assert state.reason == "pull_request_changed_during_evaluation"


def test_closed_or_merged_pr_fails_closed(store):
    state = reconcile(store, FakeGitHub(prs=[pr(state="closed"), pr(state="closed")]))
    assert state.state == "FAIL" and state.reason == "pull_request_not_open"


def test_repository_or_pr_identity_mismatch_fails_closed(store):
    state = reconcile(
        store, FakeGitHub(prs=[pr(repository_id=42), pr(repository_id=42)])
    )
    assert state.state == "FAIL"


def test_branch_ref_mismatch_fails_closed(store):
    state = reconcile(
        store,
        FakeGitHub(
            prs=[pr(head_ref="refs/heads/attacker"), pr(head_ref="refs/heads/attacker")]
        ),
    )
    assert state.state == "FAIL"


def test_state_store_compare_and_set_rejects_stale_worker(store):
    first = GateState("PASS", 1, HEAD, BASE, "first", 10)
    second = GateState("FAIL", 1, HEAD, BASE, "late", 11)
    assert store.compare_and_set("scope", 0, first)
    assert not store.compare_and_set("scope", 0, second)
    assert store.read("scope").state == "PASS"


def test_concurrent_reconcile_cannot_overwrite_newer_version(store):
    scope = f"{REPO_ID}:11"
    assert store.compare_and_set(
        scope, 0, GateState("PASS", 1, HEAD, BASE, "newer", 10)
    )
    stale = GateState("FAIL", 1, HEAD, BASE, "late stale worker", 9)
    assert not store.compare_and_set(scope, 0, stale)
    assert store.read(scope).reason == "newer"


def test_duplicate_and_out_of_order_triggers_reconcile_current_github_state(store):
    client = FakeGitHub()
    first = reconcile(store, client)
    second = reconcile(store, client)
    assert first.state == second.state == "PASS"
    assert second.version == first.version + 1
    assert all(call[0] in {"pr", "checks"} for call in client.calls)


def test_api_error_is_not_converted_to_pass(store):
    class Broken(FakeGitHub):
        def get_pull_request(self, repository, number):
            raise TimeoutError("temporary GitHub API failure")

    with pytest.raises(TimeoutError):
        reconcile(store, Broken())
    assert store.read(f"{REPO_ID}:11").version == 0


def test_base_sha_change_before_evaluation_is_pinned_to_current_generation(store):
    changed_base = "e" * 40
    state = reconcile(
        store, FakeGitHub(prs=[pr(base_sha=changed_base), pr(base_sha=changed_base)])
    )
    assert state.state == "PASS"
    assert state.base_sha == changed_base


def test_conflicting_completed_runs_for_same_required_name_fail_closed(store):
    state = reconcile(
        store,
        FakeGitHub(
            checks=[
                check("server-regression", conclusion="success"),
                check("server-regression", conclusion="failure"),
                check("client-regression"),
            ]
        ),
    )
    assert state.state == "FAIL"
    assert "server-regression" in state.reason


def test_reconcile_persists_new_sha_and_base_generation(store):
    new_head, new_base = "c" * 40, "d" * 40

    class UpdatedPRClient(FakeGitHub):
        def get_pull_request(self, repository, number):
            self.calls.append(("pr", repository, number))
            return pr(head_sha=new_head, base_sha=new_base)

        def list_check_runs(self, repository, head_sha):
            self.calls.append(("checks", repository, head_sha))
            assert head_sha == new_head
            return [
                check("server-regression", head_sha=new_head),
                check("client-regression", head_sha=new_head),
            ]

    state = reconcile(store, UpdatedPRClient())
    assert state.state == "PASS"
    assert (state.head_sha, state.base_sha) == (new_head, new_base)
