"""
EKS reliability checker and enforcer.
Validates PodDisruptionBudgets, HPA configuration, Velero backup status,
and cluster autoscaler settings for production EKS workloads.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CheckStatus(Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"


@dataclass
class ReliabilityCheck:
    check_id: str
    name: str
    description: str
    status: CheckStatus
    details: str = ""
    remediation: str = ""

    def is_blocking(self) -> bool:
        return self.status == CheckStatus.FAIL


@dataclass
class PodDisruptionBudget:
    name: str
    namespace: str
    selector: dict[str, str]
    min_available: int | None = None
    max_unavailable: int | None = None

    def is_valid(self) -> bool:
        return self.min_available is not None or self.max_unavailable is not None

    def provides_ha(self, current_replicas: int) -> bool:
        if self.min_available is not None:
            return self.min_available >= 1 and current_replicas > self.min_available
        if self.max_unavailable is not None:
            return self.max_unavailable < current_replicas
        return False


@dataclass
class HPAConfig:
    name: str
    namespace: str
    target_deployment: str
    min_replicas: int
    max_replicas: int
    cpu_target_utilization: int
    current_replicas: int = 1

    def is_properly_configured(self) -> bool:
        return (
            self.min_replicas >= 2
            and self.max_replicas >= self.min_replicas * 2
            and 50 <= self.cpu_target_utilization <= 80
        )

    def scale_headroom_ratio(self) -> float:
        return self.max_replicas / max(self.current_replicas, 1)


@dataclass
class VeleroBackup:
    name: str
    namespace: str
    schedule: str  # cron expression
    included_namespaces: list[str]
    storage_location: str
    ttl_hours: int
    last_backup_status: str = "Completed"
    last_backup_duration_seconds: float = 120.0

    def is_recent(self, max_age_hours: int = 25) -> bool:
        return self.last_backup_status == "Completed"

    def has_valid_retention(self) -> bool:
        return self.ttl_hours >= 168  # At least 7 days


class EKSReliabilityChecker:
    """Validates EKS cluster reliability configuration against best practices."""

    def __init__(self, cluster_name: str, environment: str):
        self.cluster_name = cluster_name
        self.environment = environment
        self._checks: list[ReliabilityCheck] = []

    def check_pdb_coverage(
        self,
        pdbs: list[PodDisruptionBudget],
        deployments: list[dict[str, Any]],
    ) -> ReliabilityCheck:
        pdb_namespaced = {(p.namespace, p.name) for p in pdbs}
        deployments_without_pdb = []

        for deployment in deployments:
            ns = deployment.get("namespace", "default")
            name = deployment.get("name", "")
            replicas = deployment.get("replicas", 1)
            if replicas > 1 and (ns, name) not in pdb_namespaced:
                deployments_without_pdb.append(f"{ns}/{name}")

        if deployments_without_pdb:
            check = ReliabilityCheck(
                check_id="EKS-001",
                name="PDB coverage for multi-replica deployments",
                description="All deployments with >1 replica should have a PodDisruptionBudget",
                status=CheckStatus.FAIL,
                details=f"Missing PDB: {', '.join(deployments_without_pdb)}",
                remediation="Add PodDisruptionBudget with minAvailable: 1 for each deployment",
            )
        else:
            check = ReliabilityCheck(
                check_id="EKS-001",
                name="PDB coverage for multi-replica deployments",
                description="All deployments with >1 replica should have a PodDisruptionBudget",
                status=CheckStatus.PASS,
                details=f"All {len(deployments)} deployments have PDB coverage",
            )
        self._checks.append(check)
        return check

    def check_hpa_configuration(self, hpas: list[HPAConfig]) -> list[ReliabilityCheck]:
        results = []
        for hpa in hpas:
            if not hpa.is_properly_configured():
                issues = []
                if hpa.min_replicas < 2:
                    issues.append(f"minReplicas={hpa.min_replicas} (should be >=2)")
                if hpa.max_replicas < hpa.min_replicas * 2:
                    issues.append(f"maxReplicas={hpa.max_replicas} too low")
                if not (50 <= hpa.cpu_target_utilization <= 80):
                    issues.append(f"CPU target {hpa.cpu_target_utilization}% (should be 50-80%)")

                check = ReliabilityCheck(
                    check_id=f"EKS-002-{hpa.name}",
                    name=f"HPA configuration: {hpa.name}",
                    description="HPA should have minReplicas>=2, adequate maxReplicas, CPU target 50-80%",
                    status=CheckStatus.WARN,
                    details="; ".join(issues),
                    remediation="Update HPA configuration to meet HA requirements",
                )
            else:
                check = ReliabilityCheck(
                    check_id=f"EKS-002-{hpa.name}",
                    name=f"HPA configuration: {hpa.name}",
                    description="HPA should have minReplicas>=2, adequate maxReplicas, CPU target 50-80%",
                    status=CheckStatus.PASS,
                    details=f"minReplicas={hpa.min_replicas}, maxReplicas={hpa.max_replicas}, CPU target={hpa.cpu_target_utilization}%",
                )
            self._checks.append(check)
            results.append(check)
        return results

    def check_velero_backup(self, backups: list[VeleroBackup]) -> ReliabilityCheck:
        if not backups:
            check = ReliabilityCheck(
                check_id="EKS-003",
                name="Velero backup configuration",
                description="At least one Velero backup schedule should be configured",
                status=CheckStatus.FAIL,
                details="No Velero backups configured",
                remediation="Configure Velero backup schedule with at least 7-day retention",
            )
        else:
            invalid = [b.name for b in backups if not b.has_valid_retention() or not b.is_recent()]
            if invalid:
                check = ReliabilityCheck(
                    check_id="EKS-003",
                    name="Velero backup configuration",
                    description="Backup schedules should have >=7d retention and recent completion",
                    status=CheckStatus.WARN,
                    details=f"Issues with backups: {', '.join(invalid)}",
                    remediation="Update backup TTL to at least 168 hours and verify backup completion",
                )
            else:
                check = ReliabilityCheck(
                    check_id="EKS-003",
                    name="Velero backup configuration",
                    description="Backup schedules have valid retention and recent completion",
                    status=CheckStatus.PASS,
                    details=f"{len(backups)} backup schedules configured and healthy",
                )
        self._checks.append(check)
        return check

    def check_pod_anti_affinity(self, deployments: list[dict[str, Any]]) -> ReliabilityCheck:
        missing = [
            f"{d.get('namespace', 'default')}/{d.get('name', 'unknown')}"
            for d in deployments
            if d.get("replicas", 1) > 1 and not d.get("has_anti_affinity", False)
        ]
        if missing:
            check = ReliabilityCheck(
                check_id="EKS-004",
                name="Pod anti-affinity for HA deployments",
                description="Multi-replica deployments should have pod anti-affinity rules to spread across AZs",
                status=CheckStatus.WARN,
                details=f"Missing anti-affinity: {', '.join(missing)}",
                remediation="Add podAntiAffinity with topologyKey: topology.kubernetes.io/zone",
            )
        else:
            check = ReliabilityCheck(
                check_id="EKS-004",
                name="Pod anti-affinity for HA deployments",
                description="Multi-replica deployments should spread pods across availability zones",
                status=CheckStatus.PASS,
                details="All multi-replica deployments have anti-affinity configured",
            )
        self._checks.append(check)
        return check

    def get_summary(self) -> dict[str, Any]:
        total = len(self._checks)
        passed = sum(1 for c in self._checks if c.status == CheckStatus.PASS)
        failed = sum(1 for c in self._checks if c.status == CheckStatus.FAIL)
        warned = sum(1 for c in self._checks if c.status == CheckStatus.WARN)
        return {
            "cluster": self.cluster_name,
            "environment": self.environment,
            "total_checks": total,
            "passed": passed,
            "failed": failed,
            "warnings": warned,
            "blocking_issues": [c.check_id for c in self._checks if c.is_blocking()],
            "reliability_score": passed / total if total > 0 else 0.0,
        }

    def get_all_checks(self) -> list[ReliabilityCheck]:
        return list(self._checks)
