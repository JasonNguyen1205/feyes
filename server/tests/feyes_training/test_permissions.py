from feyes_training.permissions import (
    Capability, Principal, Role, authorize,
)


def test_anonymous_can_read_and_execute_operation_tasks():
    anonymous = Principal()
    assert authorize(anonymous, Capability.OPERATION_READ).allowed
    assert authorize(anonymous, Capability.OPERATION_EXECUTE).allowed


def test_anonymous_cannot_access_review_or_privileged_mutations():
    anonymous = Principal()
    for capability in (
        Capability.REVIEW_READ,
        Capability.REVIEW_SUBMIT,
        Capability.REVIEW_ADJUDICATE,
        Capability.REVIEW_ASSIGN,
        Capability.CONFIG_MUTATE,
        Capability.GOLDEN_MUTATE,
    ):
        decision = authorize(anonymous, capability)
        assert not decision.allowed
        assert decision.reason == "authentication_required"


def test_reviewer_can_only_read_and_submit_own_assignment():
    peter = Principal(subject="peter", role=Role.REVIEWER)
    assert authorize(peter, Capability.REVIEW_READ,
                     assigned_reviewer_id="peter").allowed
    assert authorize(peter, Capability.REVIEW_SUBMIT,
                     assigned_reviewer_id="peter").allowed
    decision = authorize(peter, Capability.REVIEW_SUBMIT,
                         assigned_reviewer_id="alvin")
    assert not decision.allowed
    assert decision.reason == "assignment_not_owned_by_principal"


def test_reviewer_cannot_adjudicate_or_change_configuration():
    reviewer = Principal(subject="peter", role=Role.REVIEWER)
    assert not authorize(reviewer, Capability.REVIEW_ADJUDICATE).allowed
    assert not authorize(reviewer, Capability.CONFIG_MUTATE).allowed
    assert not authorize(reviewer, Capability.GOLDEN_MUTATE).allowed


def test_adjudicator_and_admin_have_expected_privileges():
    adjudicator = Principal(subject="lead", role=Role.ADJUDICATOR)
    assert authorize(adjudicator, Capability.REVIEW_ADJUDICATE).allowed
    assert not authorize(adjudicator, Capability.REVIEW_ASSIGN).allowed
    admin = Principal(subject="admin", role=Role.ADMIN)
    assert authorize(admin, Capability.REVIEW_ASSIGN).allowed
    assert authorize(admin, Capability.CONFIG_MUTATE).allowed


def test_missing_identity_never_grants_authenticated_role_access():
    forged = Principal(subject=None, role=Role.REVIEWER)
    decision = authorize(forged, Capability.REVIEW_SUBMIT,
                         assigned_reviewer_id="None")
    assert not decision.allowed
    assert decision.reason == "authentication_required"
