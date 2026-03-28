"""
Failure mode catalogue and remediation playbooks.
Documents observed failure modes from chaos experiments and maps them
to concrete remediation actions for wealthtech infrastructure.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FailureCategory(Enum):
    NETWORK = "network"
    COMPUTE = "compute"
    DATABASE = "database"
    DEPENDENCY = "dependency"
    CONFIGURATION = "configuration"
    CAPACITY = "capacity"


@dataclass
class FailureMode:
    id: str
    name: str
    category: FailureCategory
    severity: Severity
    description: str
    trigger_condition: str
    observed_impact: str
    remediation_steps: list[str]
    prevention_measures: list[str]
    discovered_by_experiment: str = ""
    is_remediated: bool = False

    def to_runbook_entry(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "severity": self.severity.value,
            "trigger": self.trigger_condition,
            "steps": self.remediation_steps,
            "remediated": self.is_remediated,
        }


class FailureModeRegistry:
    """Registry of all known failure modes with search and reporting capabilities."""

    def __init__(self):
        self._modes: dict[str, FailureMode] = {}

    def register(self, mode: FailureMode) -> None:
        self._modes[mode.id] = mode

    def get(self, failure_id: str) -> FailureMode:
        if failure_id not in self._modes:
            raise KeyError(f"Unknown failure mode: {failure_id}")
        return self._modes[failure_id]

    def get_by_severity(self, severity: Severity) -> list[FailureMode]:
        return [m for m in self._modes.values() if m.severity == severity]

    def get_by_category(self, category: FailureCategory) -> list[FailureMode]:
        return [m for m in self._modes.values() if m.category == category]

    def get_unresolved(self) -> list[FailureMode]:
        return [m for m in self._modes.values() if not m.is_remediated]

    def get_critical_unresolved(self) -> list[FailureMode]:
        return [m for m in self.get_unresolved() if m.severity == Severity.CRITICAL]

    def mark_remediated(self, failure_id: str) -> None:
        self._modes[failure_id].is_remediated = True

    def count(self) -> int:
        return len(self._modes)

    def remediation_rate(self) -> float:
        if not self._modes:
            return 1.0
        remediated = sum(1 for m in self._modes.values() if m.is_remediated)
        return remediated / len(self._modes)

    def generate_report(self) -> dict[str, Any]:
        return {
            "total_failure_modes": self.count(),
            "remediated": sum(1 for m in self._modes.values() if m.is_remediated),
            "unresolved": len(self.get_unresolved()),
            "critical_unresolved": len(self.get_critical_unresolved()),
            "by_category": {
                cat.value: len(self.get_by_category(cat))
                for cat in FailureCategory
            },
            "by_severity": {
                sev.value: len(self.get_by_severity(sev))
                for sev in Severity
            },
        }


def build_seccl_failure_catalogue() -> FailureModeRegistry:
    """Build the standard Seccl failure mode catalogue from observed chaos experiments."""
    registry = FailureModeRegistry()

    registry.register(FailureMode(
        id="FM-001",
        name="Single-AZ ELB dependency failure",
        category=FailureCategory.NETWORK,
        severity=Severity.CRITICAL,
        description="Load balancer health checks fail when primary AZ goes down, causing 30s traffic blackhole",
        trigger_condition="AZ failure affecting load balancer target group",
        observed_impact="100% error rate for 30 seconds during AZ failover",
        remediation_steps=[
            "Enable cross-zone load balancing on ALB",
            "Configure health check grace period to 60 seconds",
            "Add connection draining with 30s timeout",
            "Set deregistration delay to 10 seconds for faster failover",
        ],
        prevention_measures=[
            "Always deploy ELB target groups across 3 AZs",
            "Validate cross-zone load balancing in DR tests",
        ],
        discovered_by_experiment="seccl-az-failure-eu-west-1a",
        is_remediated=True,
    ))

    registry.register(FailureMode(
        id="FM-002",
        name="Connection pool exhaustion under CPU stress",
        category=FailureCategory.DATABASE,
        severity=Severity.HIGH,
        description="Aurora connection pool exhausts when nodes are CPU-stressed, causing downstream timeouts",
        trigger_condition="CPU > 80% on application nodes for > 5 minutes",
        observed_impact="Database connection timeouts, cascading failures to trading API",
        remediation_steps=[
            "Implement PgBouncer connection pooling layer",
            "Set connection pool max_size to 80% of Aurora max_connections",
            "Add circuit breaker with 500ms timeout and 50% error threshold",
            "Configure HPA to scale at 70% CPU (before pool exhaustion)",
        ],
        prevention_measures=[
            "Load test connection pool under peak CPU scenarios",
            "Set application-level connection timeout to 2 seconds",
        ],
        discovered_by_experiment="seccl-trading-api-cpu-stress",
        is_remediated=False,
    ))

    registry.register(FailureMode(
        id="FM-003",
        name="Missing PodDisruptionBudget causes batch disruption",
        category=FailureCategory.COMPUTE,
        severity=Severity.MEDIUM,
        description="Kubernetes node drain terminates all pods simultaneously when PDB is missing",
        trigger_condition="Node upgrade or voluntary disruption without PDB",
        observed_impact="Complete service outage during Kubernetes node pool upgrades",
        remediation_steps=[
            "Add PodDisruptionBudget with minAvailable: 2 for all critical services",
            "Set maxUnavailable: 1 for rolling update strategy",
            "Configure pod anti-affinity to spread across AZs",
        ],
        prevention_measures=[
            "OPA admission controller policy to reject Deployments without PDB",
            "CI/CD gate to check PDB presence before deployment",
        ],
        discovered_by_experiment="seccl-portfolio-pod-chaos",
        is_remediated=True,
    ))

    registry.register(FailureMode(
        id="FM-004",
        name="Aurora network latency causes transaction timeout cascade",
        category=FailureCategory.DATABASE,
        severity=Severity.HIGH,
        description="200ms network latency to Aurora causes read replica replication lag, then primary overload",
        trigger_condition="Network latency > 150ms between app and Aurora",
        observed_impact="Read replica lag > 30 seconds, primary query queue saturation",
        remediation_steps=[
            "Enable Aurora read replica auto-promotion on lag threshold",
            "Implement retry with exponential backoff (max 3 retries, 500ms base)",
            "Add read/write splitting at application layer",
            "Configure idle connection timeout to 300 seconds",
        ],
        prevention_measures=[
            "Deploy application tier in same AZ as Aurora writer",
            "Monitor replication lag with alert at 10 seconds",
        ],
        discovered_by_experiment="seccl-aurora-network-latency",
        is_remediated=False,
    ))

    registry.register(FailureMode(
        id="FM-005",
        name="Missing readiness probe causes traffic to unready pods",
        category=FailureCategory.CONFIGURATION,
        severity=Severity.MEDIUM,
        description="Kubernetes routes traffic to pods before application is ready to serve requests",
        trigger_condition="Pod restart or rolling deployment without readiness probe",
        observed_impact="Elevated error rate during deployments, false 5xx errors in SLO",
        remediation_steps=[
            "Add HTTP readiness probe with /healthz/ready endpoint",
            "Set initialDelaySeconds: 10, periodSeconds: 5, failureThreshold: 3",
            "Implement /healthz/ready to check DB connectivity and dependency health",
        ],
        prevention_measures=[
            "CI/CD gate to validate readiness and liveness probes in Helm values",
            "OPA policy to reject Deployments without readiness probes",
        ],
        discovered_by_experiment="seccl-portfolio-pod-chaos",
        is_remediated=True,
    ))

    return registry
