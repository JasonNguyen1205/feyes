"""Explicit authorization policy for FEYES operation and review workflows.

Operation work is intentionally available to anonymous clients. Review and
adjudication are identity-bound and fail closed. This module is policy-only;
it does not add authentication middleware to the existing Production API.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    ANONYMOUS = "anonymous"
    OPERATOR = "operator"
    REVIEWER = "reviewer"
    ADJUDICATOR = "adjudicator"
    ADMIN = "admin"


class Capability(str, Enum):
    OPERATION_READ = "operation.read"
    OPERATION_EXECUTE = "operation.execute"
    REVIEW_READ = "review.read"
    REVIEW_SUBMIT = "review.submit"
    REVIEW_ADJUDICATE = "review.adjudicate"
    REVIEW_ASSIGN = "review.assign"
    CONFIG_MUTATE = "config.mutate"
    GOLDEN_MUTATE = "golden.mutate"


@dataclass(frozen=True)
class Principal:
    subject: str | None = None
    role: Role = Role.ANONYMOUS

    @property
    def authenticated(self) -> bool:
        return self.role is not Role.ANONYMOUS and bool(self.subject)


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str


# Anonymous access is deliberately restricted to routine operation tasks.
# Mutating product configuration / golden references remains privileged.
_ROLE_CAPABILITIES: dict[Role, frozenset[Capability]] = {
    Role.ANONYMOUS: frozenset({Capability.OPERATION_READ, Capability.OPERATION_EXECUTE}),
    Role.OPERATOR: frozenset({
        Capability.OPERATION_READ, Capability.OPERATION_EXECUTE,
    }),
    Role.REVIEWER: frozenset({
        Capability.OPERATION_READ, Capability.OPERATION_EXECUTE,
        Capability.REVIEW_READ, Capability.REVIEW_SUBMIT,
    }),
    Role.ADJUDICATOR: frozenset({
        Capability.OPERATION_READ, Capability.OPERATION_EXECUTE,
        Capability.REVIEW_READ, Capability.REVIEW_SUBMIT,
        Capability.REVIEW_ADJUDICATE,
    }),
    Role.ADMIN: frozenset(Capability),
}


def authorize(
    principal: Principal,
    capability: Capability,
    *,
    assigned_reviewer_id: str | None = None,
) -> AuthorizationDecision:
    """Evaluate a capability; review access is restricted to own assignments."""
    if capability not in _ROLE_CAPABILITIES[principal.role]:
        if principal.role is Role.ANONYMOUS:
            return AuthorizationDecision(False, "authentication_required")
        return AuthorizationDecision(False, "insufficient_role")

    if capability in {Capability.REVIEW_READ, Capability.REVIEW_SUBMIT}:
        if not principal.authenticated:
            return AuthorizationDecision(False, "authentication_required")
        if principal.role is not Role.ADMIN:
            if not assigned_reviewer_id or principal.subject != assigned_reviewer_id:
                return AuthorizationDecision(False, "assignment_not_owned_by_principal")

    if capability in {Capability.REVIEW_ADJUDICATE, Capability.REVIEW_ASSIGN,
                      Capability.CONFIG_MUTATE, Capability.GOLDEN_MUTATE}:
        if not principal.authenticated:
            return AuthorizationDecision(False, "authentication_required")

    return AuthorizationDecision(True, "allowed")
