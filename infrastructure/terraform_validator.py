"""
Terraform plan drift detection and compliance validation.
Validates Terraform plans against OPA policies before apply,
and detects infrastructure drift for fintech compliance.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class PolicyDecision(Enum):
    ALLOW = "allow"
    DENY = "deny"
    WARN = "warn"


class ChangeType(Enum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    REPLACE = "replace"
    NO_CHANGE = "no-op"


@dataclass
class TerraformResource:
    address: str
    resource_type: str
    provider: str
    change_type: ChangeType
    attributes: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)

    def has_required_tags(self, required: list[str]) -> bool:
        return all(tag in self.tags for tag in required)

    def is_destructive(self) -> bool:
        return self.change_type in (ChangeType.DELETE, ChangeType.REPLACE)


@dataclass
class TerraformPlan:
    plan_id: str
    workspace: str
    resources: list[TerraformResource] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)

    def get_creates(self) -> list[TerraformResource]:
        return [r for r in self.resources if r.change_type == ChangeType.CREATE]

    def get_deletes(self) -> list[TerraformResource]:
        return [r for r in self.resources if r.change_type == ChangeType.DELETE]

    def get_destructive_changes(self) -> list[TerraformResource]:
        return [r for r in self.resources if r.is_destructive()]

    def resource_count_by_type(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self.resources:
            counts[r.resource_type] = counts.get(r.resource_type, 0) + 1
        return counts


@dataclass
class PolicyViolation:
    policy_id: str
    policy_name: str
    resource_address: str
    decision: PolicyDecision
    message: str
    severity: str  # critical, high, medium, low


class OPAPolicyValidator:
    """Simulates OPA policy validation for Terraform plans."""

    REQUIRED_TAGS = ["Environment", "Team", "CostCentre", "ManagedBy"]
    REQUIRED_ENCRYPTION_TYPES = ["aws_s3_bucket", "aws_rds_instance", "aws_rds_cluster", "aws_ebs_volume"]
    MAX_DESTRUCTIVE_CHANGES_PROD = 0

    def __init__(self, environment: str):
        self.environment = environment
        self._violations: list[PolicyViolation] = []

    def validate_plan(self, plan: TerraformPlan) -> list[PolicyViolation]:
        self._violations.clear()
        self._check_required_tags(plan)
        self._check_encryption(plan)
        self._check_destructive_in_prod(plan)
        self._check_iam_wildcards(plan)
        return list(self._violations)

    def _check_required_tags(self, plan: TerraformPlan) -> None:
        for resource in plan.resources:
            if resource.change_type == ChangeType.NO_CHANGE:
                continue
            missing = [t for t in self.REQUIRED_TAGS if t not in resource.tags]
            if missing:
                self._violations.append(PolicyViolation(
                    policy_id="POL-001",
                    policy_name="Required tag enforcement",
                    resource_address=resource.address,
                    decision=PolicyDecision.DENY,
                    message=f"Missing required tags: {', '.join(missing)}",
                    severity="high",
                ))

    def _check_encryption(self, plan: TerraformPlan) -> None:
        for resource in plan.resources:
            if resource.resource_type not in self.REQUIRED_ENCRYPTION_TYPES:
                continue
            encrypted = resource.attributes.get("encrypted", resource.attributes.get("storage_encrypted", False))
            if not encrypted:
                self._violations.append(PolicyViolation(
                    policy_id="POL-002",
                    policy_name="Encryption at rest enforcement",
                    resource_address=resource.address,
                    decision=PolicyDecision.DENY,
                    message=f"Resource {resource.resource_type} must have encryption enabled",
                    severity="critical",
                ))

    def _check_destructive_in_prod(self, plan: TerraformPlan) -> None:
        if self.environment != "production":
            return
        destructive = plan.get_destructive_changes()
        if len(destructive) > self.MAX_DESTRUCTIVE_CHANGES_PROD:
            for resource in destructive:
                self._violations.append(PolicyViolation(
                    policy_id="POL-003",
                    policy_name="No destructive changes in production",
                    resource_address=resource.address,
                    decision=PolicyDecision.DENY,
                    message=f"Destructive change ({resource.change_type.value}) not allowed in production without manual approval",
                    severity="critical",
                ))

    def _check_iam_wildcards(self, plan: TerraformPlan) -> None:
        for resource in plan.resources:
            if resource.resource_type not in ("aws_iam_policy", "aws_iam_role_policy"):
                continue
            policy_doc = resource.attributes.get("policy", "")
            if '"Action":"*"' in str(policy_doc) or '"Resource":"*"' in str(policy_doc):
                self._violations.append(PolicyViolation(
                    policy_id="POL-004",
                    policy_name="IAM least privilege enforcement",
                    resource_address=resource.address,
                    decision=PolicyDecision.WARN,
                    message="IAM policy contains wildcard Action or Resource — review for least privilege",
                    severity="high",
                ))

    def get_blocking_violations(self) -> list[PolicyViolation]:
        return [v for v in self._violations if v.decision == PolicyDecision.DENY]

    def get_warning_violations(self) -> list[PolicyViolation]:
        return [v for v in self._violations if v.decision == PolicyDecision.WARN]

    def is_plan_approved(self) -> bool:
        return len(self.get_blocking_violations()) == 0

    def summary(self) -> dict[str, Any]:
        return {
            "total_violations": len(self._violations),
            "blocking": len(self.get_blocking_violations()),
            "warnings": len(self.get_warning_violations()),
            "approved": self.is_plan_approved(),
        }


class DriftDetector:
    """Detects infrastructure drift between Terraform state and actual cloud resources."""

    def __init__(self):
        self._drifted: list[dict[str, Any]] = []

    def compare_state(
        self,
        resource_address: str,
        terraform_state: dict[str, Any],
        actual_cloud: dict[str, Any],
    ) -> dict[str, Any] | None:
        drifted_attributes = {}
        for key, expected_value in terraform_state.items():
            actual_value = actual_cloud.get(key)
            if actual_value != expected_value:
                drifted_attributes[key] = {
                    "expected": expected_value,
                    "actual": actual_value,
                }

        if drifted_attributes:
            drift = {
                "resource": resource_address,
                "drifted_attributes": drifted_attributes,
                "drift_count": len(drifted_attributes),
            }
            self._drifted.append(drift)
            return drift
        return None

    def get_all_drift(self) -> list[dict[str, Any]]:
        return list(self._drifted)

    def has_drift(self) -> bool:
        return len(self._drifted) > 0

    def drift_count(self) -> int:
        return len(self._drifted)
