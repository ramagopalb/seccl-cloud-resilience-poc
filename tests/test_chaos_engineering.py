"""
Tests for chaos engineering modules.
Covers FIS experiment builder, chaos runner, gameday scheduler,
and failure mode registry.
"""
import time
import pytest

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chaos_engineering.fis_experiments import (
    FisExperimentBuilder,
    ChaosExperimentRunner,
    FaultType,
    ExperimentStatus,
    build_seccl_experiment_library,
)
from chaos_engineering.experiment_scheduler import (
    ChaosExperimentScheduler,
    GamedayFrequency,
    GamedayReport,
    ScheduledExperiment,
)
from chaos_engineering.failure_modes import (
    FailureModeRegistry,
    FailureMode,
    Severity,
    FailureCategory,
    build_seccl_failure_catalogue,
)


# ─── FisExperimentBuilder ────────────────────────────────────────────────────

class TestFisExperimentBuilder:
    def test_build_experiment_without_actions_raises(self):
        builder = FisExperimentBuilder("empty-experiment")
        builder.with_hypothesis("Some hypothesis")
        # No actions — should raise
        with pytest.raises(ValueError):
            builder.build()

    def test_build_experiment_without_hypothesis_raises(self):
        with pytest.raises(ValueError):
            (
                FisExperimentBuilder("no-hypothesis")
                .inject_az_failure("eu-west-1a", ["api"])
                .build()
            )

    def test_build_az_failure_experiment(self):
        experiment = (
            FisExperimentBuilder("az-test")
            .with_hypothesis("AZ failure is handled gracefully")
            .inject_az_failure("eu-west-1a", ["trading-api", "portfolio-service"], 300)
            .build()
        )
        assert len(experiment.actions) == 1
        assert experiment.actions[0].fault_type == FaultType.AZ_FAILURE
        assert experiment.status == ExperimentStatus.READY

    def test_build_cpu_stress_experiment(self):
        experiment = (
            FisExperimentBuilder("cpu-test")
            .with_hypothesis("CPU stress triggers HPA scale-out")
            .inject_cpu_stress("my-asg", 90, 180)
            .build()
        )
        assert experiment.actions[0].fault_type == FaultType.CPU_STRESS
        assert experiment.actions[0].parameters["cpu_percent"] == 90

    def test_build_network_latency_experiment(self):
        experiment = (
            FisExperimentBuilder("latency-test")
            .with_hypothesis("200ms latency is handled gracefully")
            .inject_network_latency("aurora.cluster", 200, 50, 120)
            .build()
        )
        assert experiment.actions[0].fault_type == FaultType.NETWORK_LATENCY
        assert experiment.actions[0].parameters["latency_ms"] == 200

    def test_build_pod_termination_experiment(self):
        experiment = (
            FisExperimentBuilder("pod-chaos")
            .with_hypothesis("50% pod loss is recovered within 90s")
            .inject_pod_termination("default", "app=api", 50, 60)
            .build()
        )
        assert experiment.actions[0].fault_type == FaultType.POD_TERMINATION
        assert experiment.actions[0].parameters["percentage"] == 50

    def test_add_stop_condition(self):
        experiment = (
            FisExperimentBuilder("stop-condition-test")
            .with_hypothesis("Stop on alarm")
            .inject_az_failure("eu-west-1a", ["api"])
            .with_cloudwatch_stop_condition("arn:aws:cloudwatch:eu-west-1:123:alarm:test")
            .build()
        )
        assert len(experiment.stop_conditions) == 1
        assert "cloudwatch" in experiment.stop_conditions[0].source

    def test_experiment_is_valid(self):
        experiment = (
            FisExperimentBuilder("valid")
            .with_hypothesis("Valid hypothesis")
            .inject_az_failure("eu-west-1a", ["svc"])
            .build()
        )
        assert experiment.is_valid() is True

    def test_experiment_has_correct_name(self):
        experiment = (
            FisExperimentBuilder("my-experiment-name")
            .with_hypothesis("Test")
            .inject_cpu_stress("asg-1", 80)
            .build()
        )
        assert experiment.name == "my-experiment-name"


# ─── ChaosExperimentRunner ───────────────────────────────────────────────────

class TestChaosExperimentRunner:
    def setup_method(self):
        self.runner = ChaosExperimentRunner()

    def _make_experiment(self, name: str):
        return (
            FisExperimentBuilder(name)
            .with_hypothesis("Test hypothesis")
            .inject_az_failure("eu-west-1a", ["api"])
            .build()
        )

    def test_run_experiment_success(self):
        exp = self._make_experiment("success-test")
        results = self.runner.run(exp, simulate_success=True)
        assert results["hypothesis_validated"] is True
        assert exp.status == ExperimentStatus.COMPLETED

    def test_run_experiment_failure_records_findings(self):
        exp = self._make_experiment("failure-test")
        results = self.runner.run(exp, simulate_success=False)
        assert results["hypothesis_validated"] is False
        assert len(self.runner.get_all_findings()) > 0

    def test_register_and_count_experiments(self):
        for i in range(3):
            exp = self._make_experiment(f"exp-{i}")
            self.runner.register(exp)
        assert self.runner.get_experiment_count() == 3

    def test_completed_count_after_run(self):
        exp = self._make_experiment("complete-test")
        self.runner.register(exp)
        self.runner.run(exp)
        assert self.runner.get_completed_count() == 1

    def test_experiment_duration_recorded(self):
        exp = self._make_experiment("duration-test")
        self.runner.run(exp)
        assert exp.duration_seconds() is not None
        assert exp.duration_seconds() >= 0


# ─── Seccl Experiment Library ────────────────────────────────────────────────

class TestSecclExperimentLibrary:
    def test_library_has_four_experiments(self):
        experiments = build_seccl_experiment_library()
        assert len(experiments) == 4

    def test_all_experiments_ready(self):
        experiments = build_seccl_experiment_library()
        for exp in experiments:
            assert exp.status == ExperimentStatus.READY

    def test_all_experiments_have_hypothesis(self):
        experiments = build_seccl_experiment_library()
        for exp in experiments:
            assert len(exp.hypothesis) > 10

    def test_all_experiments_have_actions(self):
        experiments = build_seccl_experiment_library()
        for exp in experiments:
            assert len(exp.actions) > 0

    def test_az_failure_experiment_correct_duration(self):
        experiments = build_seccl_experiment_library()
        az_exp = next(e for e in experiments if "az-failure" in e.name)
        assert az_exp.actions[0].duration_seconds == 300


# ─── ChaosExperimentScheduler ────────────────────────────────────────────────

class TestChaosExperimentScheduler:
    def setup_method(self):
        self.scheduler = ChaosExperimentScheduler()

    def test_schedule_experiment(self):
        scheduled = self.scheduler.schedule(
            "weekly-az-chaos",
            "0 10 * * MON",
            GamedayFrequency.WEEKLY,
            "staging",
            "#chaos-alerts",
        )
        assert scheduled.experiment_name == "weekly-az-chaos"
        assert scheduled.environment == "staging"

    def test_get_all_scheduled(self):
        self.scheduler.schedule("exp-1", "0 10 * * MON", GamedayFrequency.WEEKLY, "staging", "#test")
        self.scheduler.schedule("exp-2", "0 10 * * MON", GamedayFrequency.MONTHLY, "staging", "#test")
        assert len(self.scheduler.get_all_scheduled()) == 2

    def test_get_by_environment(self):
        self.scheduler.schedule("staging-exp", "0 * * * *", GamedayFrequency.WEEKLY, "staging", "#c")
        self.scheduler.schedule("prod-exp", "0 * * * *", GamedayFrequency.MONTHLY, "production", "#c")
        staging = self.scheduler.get_by_environment("staging")
        assert len(staging) == 1
        assert staging[0].experiment_name == "staging-exp"

    def test_record_execution_success(self):
        scheduled = self.scheduler.schedule("test-exp", "0 * * * *", GamedayFrequency.WEEKLY, "staging", "#c")
        exp_id = scheduled.experiment_id
        self.scheduler.record_execution(exp_id, success=True)
        updated = self.scheduler.get_all_scheduled()[0]
        assert updated.run_count == 1
        assert updated.pass_count == 1

    def test_record_execution_failure(self):
        scheduled = self.scheduler.schedule("fail-exp", "0 * * * *", GamedayFrequency.WEEKLY, "staging", "#c")
        self.scheduler.record_execution(scheduled.experiment_id, success=False)
        assert self.scheduler.get_all_scheduled()[0].fail_count == 1

    def test_unknown_experiment_raises(self):
        with pytest.raises(KeyError):
            self.scheduler.record_execution("nonexistent-id", True)

    def test_generate_gameday_report(self):
        results = [{"passed": True}, {"passed": True}, {"passed": False}]
        findings = [{"severity": "medium", "description": "latency spike"}]
        report = self.scheduler.generate_gameday_report(results, findings, ["fix latency"])
        assert report.total_experiments == 3
        assert report.passed == 2
        assert report.failed == 1
        assert report.pass_rate() == pytest.approx(2 / 3)

    def test_gameday_report_no_critical_findings(self):
        results = [{"passed": True}]
        findings = [{"severity": "low", "description": "minor issue"}]
        report = self.scheduler.generate_gameday_report(results, findings, [])
        assert report.has_critical_findings() is False

    def test_overall_success_rate_no_runs(self):
        self.scheduler.schedule("new-exp", "0 * * * *", GamedayFrequency.WEEKLY, "staging", "#c")
        rate = self.scheduler.get_overall_success_rate()
        assert rate == 1.0


# ─── FailureModeRegistry ─────────────────────────────────────────────────────

class TestFailureModeRegistry:
    def setup_method(self):
        self.registry = build_seccl_failure_catalogue()

    def test_catalogue_has_five_modes(self):
        assert self.registry.count() == 5

    def test_get_by_severity_critical(self):
        critical = self.registry.get_by_severity(Severity.CRITICAL)
        assert len(critical) >= 1

    def test_get_by_category_network(self):
        network = self.registry.get_by_category(FailureCategory.NETWORK)
        assert len(network) >= 1

    def test_get_unresolved(self):
        unresolved = self.registry.get_unresolved()
        assert isinstance(unresolved, list)
        assert len(unresolved) < self.registry.count()

    def test_mark_remediated(self):
        unresolved_before = len(self.registry.get_unresolved())
        # Find one unresolved
        unresolved = self.registry.get_unresolved()
        if unresolved:
            self.registry.mark_remediated(unresolved[0].id)
            assert len(self.registry.get_unresolved()) == unresolved_before - 1

    def test_remediation_rate_between_0_and_1(self):
        rate = self.registry.remediation_rate()
        assert 0.0 <= rate <= 1.0

    def test_generate_report_structure(self):
        report = self.registry.generate_report()
        assert "total_failure_modes" in report
        assert "remediated" in report
        assert "unresolved" in report
        assert report["total_failure_modes"] == 5

    def test_get_known_failure_mode(self):
        mode = self.registry.get("FM-001")
        assert mode.id == "FM-001"
        assert mode.severity == Severity.CRITICAL

    def test_get_unknown_failure_mode_raises(self):
        with pytest.raises(KeyError):
            self.registry.get("FM-999")

    def test_failure_mode_runbook_entry(self):
        mode = self.registry.get("FM-001")
        entry = mode.to_runbook_entry()
        assert "id" in entry
        assert "steps" in entry
        assert len(entry["steps"]) > 0
