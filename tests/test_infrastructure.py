"""
Tests for infrastructure reliability and FinOps modules.
Covers EKS reliability checks, Terraform OPA validation,
drift detection, and cost optimisation tooling.
"""
import pytest

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from infrastructure.eks_reliability import (
    EKSReliabilityChecker,
    PodDisruptionBudget,
    HPAConfig,
    VeleroBackup,
    CheckStatus,
)
from infrastructure.terraform_validator import (
    TerraformPlan,
    TerraformResource,
    OPAPolicyValidator,
    DriftDetector,
    ChangeType,
    PolicyDecision,
)
from infrastructure.cost_optimiser import (
    EC2InstanceMetrics,
    EC2RightsizingEngine,
    CostAnomalyDetector,
    FinOpsReporter,
    SpotStrategy,
)


# ─── EKSReliabilityChecker ───────────────────────────────────────────────────

class TestPodDisruptionBudget:
    def test_pdb_valid_with_min_available(self):
        pdb = PodDisruptionBudget("my-pdb", "default", {"app": "api"}, min_available=2)
        assert pdb.is_valid() is True

    def test_pdb_valid_with_max_unavailable(self):
        pdb = PodDisruptionBudget("my-pdb", "default", {"app": "api"}, max_unavailable=1)
        assert pdb.is_valid() is True

    def test_pdb_invalid_with_neither(self):
        pdb = PodDisruptionBudget("my-pdb", "default", {"app": "api"})
        assert pdb.is_valid() is False

    def test_pdb_provides_ha_with_min_available(self):
        pdb = PodDisruptionBudget("p", "ns", {}, min_available=2)
        assert pdb.provides_ha(3) is True

    def test_pdb_not_ha_with_insufficient_replicas(self):
        pdb = PodDisruptionBudget("p", "ns", {}, min_available=2)
        assert pdb.provides_ha(2) is False


class TestHPAConfig:
    def test_properly_configured_hpa(self):
        hpa = HPAConfig("api-hpa", "default", "api-deployment", min_replicas=2, max_replicas=10, cpu_target_utilization=70)
        assert hpa.is_properly_configured() is True

    def test_hpa_min_replicas_too_low(self):
        hpa = HPAConfig("api-hpa", "default", "api", min_replicas=1, max_replicas=10, cpu_target_utilization=70)
        assert hpa.is_properly_configured() is False

    def test_hpa_max_too_close_to_min(self):
        hpa = HPAConfig("api-hpa", "default", "api", min_replicas=3, max_replicas=4, cpu_target_utilization=70)
        assert hpa.is_properly_configured() is False

    def test_hpa_cpu_target_too_high(self):
        hpa = HPAConfig("api-hpa", "default", "api", min_replicas=2, max_replicas=10, cpu_target_utilization=95)
        assert hpa.is_properly_configured() is False

    def test_hpa_scale_headroom_ratio(self):
        hpa = HPAConfig("api-hpa", "default", "api", min_replicas=2, max_replicas=10, cpu_target_utilization=70, current_replicas=5)
        assert hpa.scale_headroom_ratio() == 2.0


class TestVeleroBackup:
    def test_backup_with_valid_retention(self):
        backup = VeleroBackup("daily", "velero", "0 2 * * *", ["default"], "s3://backup", ttl_hours=168)
        assert backup.has_valid_retention() is True

    def test_backup_with_insufficient_retention(self):
        backup = VeleroBackup("hourly", "velero", "0 * * * *", ["default"], "s3://backup", ttl_hours=24)
        assert backup.has_valid_retention() is False

    def test_recent_completed_backup(self):
        backup = VeleroBackup("daily", "velero", "0 2 * * *", ["default"], "s3://backup", ttl_hours=168)
        assert backup.is_recent() is True


class TestEKSReliabilityChecker:
    def setup_method(self):
        self.checker = EKSReliabilityChecker("seccl-production", "production")

    def test_pdb_coverage_all_covered(self):
        pdbs = [
            PodDisruptionBudget("api-pdb", "default", {"app": "api"}, min_available=2),
            PodDisruptionBudget("portfolio-pdb", "default", {"app": "portfolio"}, min_available=2),
        ]
        deployments = [
            {"name": "api-pdb", "namespace": "default", "replicas": 3},
            {"name": "portfolio-pdb", "namespace": "default", "replicas": 3},
        ]
        check = self.checker.check_pdb_coverage(pdbs, deployments)
        assert check.status == CheckStatus.PASS

    def test_pdb_coverage_missing_pdb(self):
        pdbs = []
        deployments = [{"name": "api", "namespace": "default", "replicas": 3}]
        check = self.checker.check_pdb_coverage(pdbs, deployments)
        assert check.status == CheckStatus.FAIL
        assert check.is_blocking() is True

    def test_hpa_check_valid_config(self):
        hpas = [HPAConfig("api-hpa", "default", "api", 2, 10, 70)]
        results = self.checker.check_hpa_configuration(hpas)
        assert results[0].status == CheckStatus.PASS

    def test_hpa_check_invalid_config(self):
        hpas = [HPAConfig("api-hpa", "default", "api", 1, 3, 90)]
        results = self.checker.check_hpa_configuration(hpas)
        assert results[0].status == CheckStatus.WARN

    def test_velero_backup_check_pass(self):
        backups = [VeleroBackup("daily", "velero", "0 2 * * *", ["default"], "s3://bkp", 168)]
        check = self.checker.check_velero_backup(backups)
        assert check.status == CheckStatus.PASS

    def test_velero_backup_check_no_backups(self):
        check = self.checker.check_velero_backup([])
        assert check.status == CheckStatus.FAIL

    def test_anti_affinity_check_pass(self):
        deployments = [{"name": "api", "namespace": "default", "replicas": 3, "has_anti_affinity": True}]
        check = self.checker.check_pod_anti_affinity(deployments)
        assert check.status == CheckStatus.PASS

    def test_anti_affinity_check_missing(self):
        deployments = [{"name": "api", "namespace": "default", "replicas": 3, "has_anti_affinity": False}]
        check = self.checker.check_pod_anti_affinity(deployments)
        assert check.status == CheckStatus.WARN

    def test_reliability_score_in_range(self):
        pdbs = [PodDisruptionBudget("p", "default", {}, min_available=1)]
        deployments = [{"name": "p", "namespace": "default", "replicas": 3, "has_anti_affinity": True}]
        self.checker.check_pdb_coverage(pdbs, deployments)
        self.checker.check_velero_backup([VeleroBackup("b", "v", "*", ["d"], "s3://b", 168)])
        summary = self.checker.get_summary()
        assert 0.0 <= summary["reliability_score"] <= 1.0


# ─── TerraformValidator ───────────────────────────────────────────────────────

class TestOPAPolicyValidator:
    def setup_method(self):
        self.validator = OPAPolicyValidator(environment="staging")

    def _make_resource(self, rtype: str, change_type: ChangeType = ChangeType.CREATE,
                       tags: dict | None = None, attributes: dict | None = None) -> TerraformResource:
        return TerraformResource(
            address=f"aws_{rtype}.main",
            resource_type=rtype,
            provider="aws",
            change_type=change_type,
            tags=tags or {"Environment": "staging", "Team": "platform", "CostCentre": "eng", "ManagedBy": "terraform"},
            attributes=attributes or {},
        )

    def test_compliant_resource_no_violations(self):
        plan = TerraformPlan("plan-01", "staging", [self._make_resource("aws_instance")])
        violations = self.validator.validate_plan(plan)
        assert len(violations) == 0
        assert self.validator.is_plan_approved() is True

    def test_missing_tags_triggers_violation(self):
        resource = TerraformResource("aws_instance.main", "aws_instance", "aws", ChangeType.CREATE, tags={"Environment": "staging"})
        plan = TerraformPlan("plan-02", "staging", [resource])
        violations = self.validator.validate_plan(plan)
        assert any(v.policy_id == "POL-001" for v in violations)

    def test_missing_encryption_on_s3_triggers_violation(self):
        resource = self._make_resource("aws_s3_bucket", attributes={"encrypted": False})
        plan = TerraformPlan("plan-03", "staging", [resource])
        violations = self.validator.validate_plan(plan)
        assert any(v.policy_id == "POL-002" for v in violations)

    def test_encrypted_s3_no_violation(self):
        resource = self._make_resource("aws_s3_bucket", attributes={"encrypted": True})
        plan = TerraformPlan("plan-04", "staging", [resource])
        violations = self.validator.validate_plan(plan)
        encryption_violations = [v for v in violations if v.policy_id == "POL-002"]
        assert len(encryption_violations) == 0

    def test_destructive_in_production_blocked(self):
        prod_validator = OPAPolicyValidator(environment="production")
        resource = TerraformResource("aws_rds_cluster.main", "aws_rds_cluster", "aws",
                                     ChangeType.DELETE,
                                     tags={"Environment": "production", "Team": "t", "CostCentre": "c", "ManagedBy": "tf"},
                                     attributes={"storage_encrypted": True})
        plan = TerraformPlan("plan-05", "production", [resource])
        violations = prod_validator.validate_plan(plan)
        assert any(v.policy_id == "POL-003" for v in violations)
        assert prod_validator.is_plan_approved() is False

    def test_destructive_in_staging_allowed(self):
        resource = TerraformResource("aws_instance.main", "aws_instance", "aws",
                                     ChangeType.DELETE,
                                     tags={"Environment": "staging", "Team": "t", "CostCentre": "c", "ManagedBy": "tf"})
        plan = TerraformPlan("plan-06", "staging", [resource])
        self.validator.validate_plan(plan)
        prod_violations = [v for v in self.validator.get_blocking_violations() if v.policy_id == "POL-003"]
        assert len(prod_violations) == 0

    def test_validator_summary_approved(self):
        resource = self._make_resource("aws_instance")
        plan = TerraformPlan("plan-07", "staging", [resource])
        self.validator.validate_plan(plan)
        summary = self.validator.summary()
        assert summary["approved"] is True

    def test_terraform_plan_get_creates(self):
        r1 = self._make_resource("aws_instance", ChangeType.CREATE)
        r2 = self._make_resource("aws_s3_bucket", ChangeType.UPDATE)
        plan = TerraformPlan("p", "staging", [r1, r2])
        assert len(plan.get_creates()) == 1

    def test_terraform_plan_get_deletes(self):
        r1 = self._make_resource("aws_instance", ChangeType.DELETE)
        plan = TerraformPlan("p", "staging", [r1])
        assert len(plan.get_deletes()) == 1


class TestDriftDetector:
    def setup_method(self):
        self.detector = DriftDetector()

    def test_no_drift_when_matching(self):
        state = {"instance_type": "t3.medium", "ami": "ami-123"}
        actual = {"instance_type": "t3.medium", "ami": "ami-123"}
        result = self.detector.compare_state("aws_instance.main", state, actual)
        assert result is None
        assert self.detector.has_drift() is False

    def test_drift_detected_on_mismatch(self):
        state = {"instance_type": "t3.medium"}
        actual = {"instance_type": "t3.large"}
        result = self.detector.compare_state("aws_instance.main", state, actual)
        assert result is not None
        assert "instance_type" in result["drifted_attributes"]

    def test_drift_count_increments(self):
        self.detector.compare_state("r1", {"a": 1}, {"a": 2})
        self.detector.compare_state("r2", {"b": "x"}, {"b": "y"})
        assert self.detector.drift_count() == 2

    def test_get_all_drift_returns_list(self):
        self.detector.compare_state("r1", {"a": 1}, {"a": 2})
        all_drift = self.detector.get_all_drift()
        assert isinstance(all_drift, list)
        assert len(all_drift) == 1


# ─── CostOptimiser ────────────────────────────────────────────────────────────

class TestEC2RightsizingEngine:
    def setup_method(self):
        self.engine = EC2RightsizingEngine()

    def test_overprovisioned_instance_gets_recommendation(self):
        instance = EC2InstanceMetrics("i-001", "m5.xlarge", 8.0, 15.0, 174.0, "eu-west-1", "staging", "web")
        rec = self.engine.analyse(instance)
        assert rec is not None
        assert rec.recommended_type == "m5.large"
        assert rec.estimated_monthly_savings > 0

    def test_properly_utilised_instance_no_recommendation(self):
        instance = EC2InstanceMetrics("i-002", "m5.xlarge", 65.0, 55.0, 174.0, "eu-west-1", "production", "web")
        rec = self.engine.analyse(instance)
        assert rec is None

    def test_savings_percentage_positive(self):
        instance = EC2InstanceMetrics("i-003", "m5.xlarge", 8.0, 10.0, 174.0, "eu-west-1", "staging", "web")
        rec = self.engine.analyse(instance)
        assert rec is not None
        assert rec.savings_percentage > 0

    def test_analyse_fleet_multiple_instances(self):
        instances = [
            EC2InstanceMetrics("i-001", "m5.xlarge", 8.0, 10.0, 174.0, "eu-west-1", "staging", "web"),
            EC2InstanceMetrics("i-002", "m5.xlarge", 8.0, 10.0, 174.0, "eu-west-1", "staging", "web"),
            EC2InstanceMetrics("i-003", "m5.large", 70.0, 60.0, 87.0, "eu-west-1", "production", "web"),
        ]
        recs = self.engine.analyse_fleet(instances)
        assert len(recs) == 2

    def test_total_savings_calculation(self):
        instances = [
            EC2InstanceMetrics("i-001", "m5.xlarge", 8.0, 10.0, 174.0, "eu-west-1", "staging", "web"),
        ]
        recs = self.engine.analyse_fleet(instances)
        savings = self.engine.total_savings(recs)
        assert savings > 0


class TestCostAnomalyDetector:
    def setup_method(self):
        self.detector = CostAnomalyDetector(anomaly_threshold_percent=20.0)

    def test_no_anomaly_within_threshold(self):
        self.detector.set_baseline("ec2", 100.0)
        result = self.detector.check("ec2", 115.0, "2026-03-01")
        assert result is None

    def test_anomaly_detected_over_threshold(self):
        self.detector.set_baseline("ec2", 100.0)
        result = self.detector.check("ec2", 150.0, "2026-03-01")
        assert result is not None
        assert result.percentage_over_budget == pytest.approx(50.0)

    def test_anomaly_is_significant(self):
        self.detector.set_baseline("lambda", 50.0)
        result = self.detector.check("lambda", 80.0, "2026-03-01")
        assert result is not None
        assert result.is_significant(threshold_percent=20.0) is True

    def test_open_anomalies_initially_all_open(self):
        self.detector.set_baseline("rds", 200.0)
        self.detector.check("rds", 300.0, "2026-03-01")
        assert len(self.detector.get_open_anomalies()) == 1

    def test_total_overspend_calculation(self):
        self.detector.set_baseline("ec2", 100.0)
        self.detector.set_baseline("rds", 200.0)
        self.detector.check("ec2", 150.0, "2026-03-01")
        self.detector.check("rds", 300.0, "2026-03-01")
        assert self.detector.total_overspend() == pytest.approx(150.0)

    def test_unknown_service_returns_none(self):
        result = self.detector.check("no_baseline_service", 999.0, "2026-03-01")
        assert result is None


class TestSpotStrategy:
    def test_stateless_strategy_is_safe(self):
        strategy = SpotStrategy("batch-jobs", ["c5", "m5"], 30, "drain")
        assert strategy.is_safe_for_stateless() is True

    def test_strategy_unsafe_with_no_fallback(self):
        strategy = SpotStrategy("stateful-db", ["r5"], 10, "drain")
        assert strategy.is_safe_for_stateless() is False

    def test_estimated_savings_percent(self):
        strategy = SpotStrategy("workers", ["m5"], 20, "restart")
        assert strategy.estimated_savings_percent == 60
