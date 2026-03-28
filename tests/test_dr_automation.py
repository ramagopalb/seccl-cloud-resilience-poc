"""
Tests for disaster recovery automation modules.
Covers Route53 failover, Aurora Global DB promotion, S3 CRR,
DR orchestrator, RTO/RPO validator, and DR runbook executor.
"""
import time
import pytest

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dr_automation.failover import (
    Route53HealthChecker,
    AuroraGlobalDBManager,
    S3CrossRegionReplication,
    DisasterRecoveryOrchestrator,
    FailoverState,
    HealthCheckResult,
    FailoverEvent,
)
from dr_automation.rto_rpo_validator import (
    RTORPOValidator,
    RTORPOTarget,
    DrTestScheduler,
)
from dr_automation.dr_runbook import (
    DrRunbookExecutor,
    RunbookStep,
    StepStatus,
    build_seccl_dr_runbook,
)


# ─── Route53HealthChecker ────────────────────────────────────────────────────

class TestRoute53HealthChecker:
    def setup_method(self):
        self.checker = Route53HealthChecker("Z123", "eu-west-1", "eu-west-2")

    def test_initial_active_region_is_primary(self):
        assert self.checker.get_active_region() == "eu-west-1"

    def test_check_endpoint_health_returns_result(self):
        result = self.checker.check_endpoint_health("eu-west-1", "api.seccl.internal")
        assert isinstance(result, HealthCheckResult)
        assert result.region == "eu-west-1"
        assert isinstance(result.healthy, bool)
        assert result.latency_ms > 0
        assert 0.0 <= result.error_rate <= 1.0

    def test_trigger_failover_changes_active_region(self):
        self.checker.trigger_failover("eu-west-2")
        assert self.checker.get_active_region() == "eu-west-2"

    def test_trigger_failover_to_unknown_region_raises(self):
        with pytest.raises(ValueError):
            self.checker.trigger_failover("us-east-1")

    def test_trigger_failover_returns_true(self):
        result = self.checker.trigger_failover("eu-west-2")
        assert result is True

    def test_health_check_within_slo(self):
        result = HealthCheckResult("eu-west-1", True, 100.0, 0.001)
        assert result.is_within_slo is True

    def test_health_check_outside_slo_high_latency(self):
        result = HealthCheckResult("eu-west-1", True, 600.0, 0.001)
        assert result.is_within_slo is False

    def test_health_check_outside_slo_high_error(self):
        result = HealthCheckResult("eu-west-1", True, 100.0, 0.05)
        assert result.is_within_slo is False

    def test_update_health_check_threshold(self):
        result = self.checker.update_health_check_threshold(3, 2)
        assert result["failure_threshold"] == 3
        assert result["success_threshold"] == 2

    def test_ttl_recommendation_under_rto_third(self):
        ttl = self.checker.get_ttl_recommendation(900)
        assert ttl <= 300
        assert ttl >= 1


# ─── AuroraGlobalDBManager ───────────────────────────────────────────────────

class TestAuroraGlobalDBManager:
    def setup_method(self):
        self.aurora = AuroraGlobalDBManager("seccl-global-db", "eu-west-1", "eu-west-2")

    def test_initial_primary_region(self):
        assert self.aurora.get_current_primary() == "eu-west-1"

    def test_get_replication_lag_positive(self):
        lag = self.aurora.get_replication_lag()
        assert lag >= 0

    def test_calculate_rpo_equals_lag(self):
        assert self.aurora.calculate_rpo() == self.aurora.get_replication_lag()

    def test_promote_secondary_changes_primary(self):
        result = self.aurora.promote_secondary("eu-west-2")
        assert self.aurora.get_current_primary() == "eu-west-2"
        assert result["status"] == "promoted"

    def test_promote_secondary_returns_rpo(self):
        result = self.aurora.promote_secondary("eu-west-2")
        assert "rpo_seconds" in result
        assert result["rpo_seconds"] >= 0

    def test_promote_current_primary_raises(self):
        with pytest.raises(ValueError):
            self.aurora.promote_secondary("eu-west-1")

    def test_validate_cluster_health_returns_bool(self):
        assert isinstance(self.aurora.validate_cluster_health("eu-west-1"), bool)

    def test_get_writer_endpoint_format(self):
        endpoint = self.aurora.get_writer_endpoint("eu-west-1")
        assert "eu-west-1" in endpoint
        assert "rds.amazonaws.com" in endpoint


# ─── S3CrossRegionReplication ────────────────────────────────────────────────

class TestS3CrossRegionReplication:
    def setup_method(self):
        self.s3 = S3CrossRegionReplication(
            "seccl-source-eu-west-1", "seccl-dest-eu-west-2",
            "eu-west-1", "eu-west-2"
        )

    def test_add_replication_rule(self):
        rule = self.s3.add_replication_rule("rule-01", prefix="audit/")
        assert rule["id"] == "rule-01"
        assert rule["status"] == "Enabled"

    def test_validate_replication_status_structure(self):
        self.s3.add_replication_rule("rule-01")
        status = self.s3.validate_replication_status()
        assert "replication_enabled" in status
        assert status["replication_enabled"] is True
        assert status["rules_count"] == 1

    def test_list_active_rules_only_enabled(self):
        self.s3.add_replication_rule("rule-01", status="Enabled")
        self.s3.add_replication_rule("rule-02", status="Disabled")
        active = self.s3.list_active_rules()
        assert len(active) == 1
        assert active[0]["id"] == "rule-01"

    def test_get_replication_metrics(self):
        metrics = self.s3.get_replication_metrics()
        assert "bytes_pending_replication" in metrics
        assert "replication_latency_p99_seconds" in metrics


# ─── DisasterRecoveryOrchestrator ────────────────────────────────────────────

class TestDisasterRecoveryOrchestrator:
    def setup_method(self):
        r53 = Route53HealthChecker("Z123", "eu-west-1", "eu-west-2")
        aurora = AuroraGlobalDBManager("seccl-global", "eu-west-1", "eu-west-2")
        s3 = S3CrossRegionReplication("src", "dst", "eu-west-1", "eu-west-2")
        self.orch = DisasterRecoveryOrchestrator(r53, aurora, s3, rto_target_seconds=900, rpo_target_seconds=300)

    def test_initial_state_is_healthy(self):
        assert self.orch.get_current_state() == FailoverState.HEALTHY

    def test_execute_failover_returns_event(self):
        event = self.orch.execute_failover("eu-west-2")
        assert isinstance(event, FailoverEvent)
        assert event.to_region == "eu-west-2"
        assert event.success is True

    def test_execute_failover_records_rto(self):
        event = self.orch.execute_failover("eu-west-2")
        assert event.rto_seconds is not None
        assert event.rto_seconds >= 0

    def test_execute_failover_records_rpo(self):
        event = self.orch.execute_failover("eu-west-2")
        assert event.rpo_seconds is not None
        assert event.rpo_seconds >= 0

    def test_rto_compliance_within_target(self):
        event = self.orch.execute_failover("eu-west-2")
        assert self.orch.validate_rto_compliance(event) is True

    def test_failover_history_recorded(self):
        self.orch.execute_failover("eu-west-2")
        history = self.orch.get_failover_history()
        assert len(history) == 1

    def test_state_after_failover_is_failed_over(self):
        self.orch.execute_failover("eu-west-2")
        assert self.orch.get_current_state() == FailoverState.FAILED_OVER


# ─── RTORPOValidator ─────────────────────────────────────────────────────────

class TestRTORPOValidator:
    def setup_method(self):
        self.validator = RTORPOValidator()

    def test_validate_trading_within_target(self):
        result = self.validator.validate_failover("trading", 250.0, 45.0)
        assert result.overall_pass is True

    def test_validate_trading_rto_exceeded(self):
        result = self.validator.validate_failover("trading", 400.0, 30.0)
        assert result.rto_pass is False
        assert result.overall_pass is False

    def test_validate_trading_rpo_exceeded(self):
        result = self.validator.validate_failover("trading", 200.0, 120.0)
        assert result.rpo_pass is False

    def test_unknown_service_raises_key_error(self):
        with pytest.raises(KeyError):
            self.validator.validate_failover("nonexistent_service", 100.0, 10.0)

    def test_compliance_summary_all_pass(self):
        self.validator.validate_failover("trading", 200.0, 30.0)
        self.validator.validate_failover("portfolio", 500.0, 100.0)
        summary = self.validator.get_compliance_summary()
        assert summary["compliance_rate"] == 1.0

    def test_compliance_summary_with_failure(self):
        self.validator.validate_failover("trading", 400.0, 30.0)
        summary = self.validator.get_compliance_summary()
        assert summary["failed"] == 1
        assert len(summary["critical_failures"]) == 1
        assert "trading" in summary["critical_failures"][0]

    def test_add_custom_target(self):
        self.validator.add_custom_target("custom_svc", 120, 30, "critical")
        result = self.validator.validate_failover("custom_svc", 100.0, 25.0)
        assert result.overall_pass is True

    def test_rto_headroom_within_limit(self):
        headroom = self.validator.get_rto_headroom("trading", 150.0)
        assert headroom < 1.0

    def test_dr_test_scheduler_schedule(self):
        scheduler = DrTestScheduler(test_frequency_days=30)
        test = scheduler.schedule_test("monthly-dr-test", ["trading", "portfolio"], "full-failover")
        assert test["name"] == "monthly-dr-test"
        assert test["status"] == "scheduled"

    def test_dr_test_scheduler_complete(self):
        scheduler = DrTestScheduler()
        scheduler.schedule_test("test-1", ["trading"])
        completed = scheduler.complete_test("test-1", {"rto": 200, "rpo": 45})
        assert completed["status"] == "completed"

    def test_dr_test_overdue_when_never_run(self):
        scheduler = DrTestScheduler(test_frequency_days=30)
        assert scheduler.is_test_overdue() is True


# ─── DrRunbookExecutor ───────────────────────────────────────────────────────

class TestDrRunbookExecutor:
    def test_build_seccl_runbook_has_steps(self):
        executor = build_seccl_dr_runbook()
        assert executor.get_step_count() == 4

    def test_dry_run_completes_successfully(self):
        executor = build_seccl_dr_runbook()
        execution = executor.execute(trigger_reason="test")
        assert execution.overall_success is True

    def test_execution_records_all_steps_passed(self):
        executor = build_seccl_dr_runbook()
        execution = executor.execute()
        assert len(execution.get_passed_steps()) == 4

    def test_audit_log_records_events(self):
        executor = build_seccl_dr_runbook()
        executor.execute()
        log = executor.get_audit_log()
        assert len(log) > 0
        event_types = [entry["event"] for entry in log]
        assert "runbook_started" in event_types
        assert "runbook_completed" in event_types

    def test_failed_step_stops_execution(self):
        executor = DrRunbookExecutor("test-runbook")
        executor.add_step(RunbookStep(
            step_id="step-01",
            name="Failing step",
            description="Always fails",
            action=lambda: {"ok": True},
            validation=lambda r: False,
        ))
        executor.add_step(RunbookStep(
            step_id="step-02",
            name="Should not run",
            description="Should be skipped",
            action=lambda: {"ok": True},
            validation=lambda r: True,
        ))
        execution = executor.execute()
        assert execution.overall_success is False
        assert len(execution.get_failed_steps()) == 1

    def test_execution_total_duration_positive(self):
        executor = build_seccl_dr_runbook()
        execution = executor.execute()
        assert execution.total_duration() is not None
        assert execution.total_duration() >= 0
