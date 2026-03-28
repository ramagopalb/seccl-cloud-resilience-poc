"""
Chaos experiment scheduler for recurring gameday automation.
Schedules and tracks chaos experiments to ensure regular resilience validation.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class GamedayFrequency(Enum):
    WEEKLY = 7
    BIWEEKLY = 14
    MONTHLY = 30
    QUARTERLY = 90


@dataclass
class ScheduledExperiment:
    experiment_id: str
    experiment_name: str
    cron_expression: str
    frequency: GamedayFrequency
    environment: str  # staging, production
    notify_slack_channel: str
    require_approval: bool = True
    last_run_at: float | None = None
    next_run_at: float = field(default_factory=time.time)
    run_count: int = 0
    pass_count: int = 0
    fail_count: int = 0

    def success_rate(self) -> float:
        if self.run_count == 0:
            return 1.0
        return self.pass_count / self.run_count

    def is_overdue(self) -> bool:
        return time.time() > self.next_run_at

    def record_run(self, success: bool) -> None:
        self.last_run_at = time.time()
        self.run_count += 1
        if success:
            self.pass_count += 1
        else:
            self.fail_count += 1
        self.next_run_at = time.time() + (self.frequency.value * 86400)


@dataclass
class GamedayReport:
    gameday_date: float
    total_experiments: int
    passed: int
    failed: int
    new_findings: list[dict[str, Any]]
    remediation_items: list[str]

    def pass_rate(self) -> float:
        if self.total_experiments == 0:
            return 1.0
        return self.passed / self.total_experiments

    def has_critical_findings(self) -> bool:
        return any(f.get("severity") == "critical" for f in self.new_findings)


class ChaosExperimentScheduler:
    """Manages chaos experiment scheduling and gameday reporting."""

    def __init__(self):
        self._scheduled: dict[str, ScheduledExperiment] = {}
        self._gameday_reports: list[GamedayReport] = []

    def schedule(
        self,
        experiment_name: str,
        cron_expression: str,
        frequency: GamedayFrequency,
        environment: str,
        slack_channel: str,
        require_approval: bool = True,
    ) -> ScheduledExperiment:
        exp_id = f"sched-{experiment_name.lower().replace(' ', '-')}"
        scheduled = ScheduledExperiment(
            experiment_id=exp_id,
            experiment_name=experiment_name,
            cron_expression=cron_expression,
            frequency=frequency,
            environment=environment,
            notify_slack_channel=slack_channel,
            require_approval=require_approval,
        )
        self._scheduled[exp_id] = scheduled
        return scheduled

    def get_overdue(self) -> list[ScheduledExperiment]:
        return [s for s in self._scheduled.values() if s.is_overdue()]

    def get_by_environment(self, environment: str) -> list[ScheduledExperiment]:
        return [s for s in self._scheduled.values() if s.environment == environment]

    def record_execution(self, experiment_id: str, success: bool) -> None:
        if experiment_id not in self._scheduled:
            raise KeyError(f"Unknown experiment ID: {experiment_id}")
        self._scheduled[experiment_id].record_run(success)

    def generate_gameday_report(
        self,
        experiment_results: list[dict[str, Any]],
        findings: list[dict[str, Any]],
        remediations: list[str],
    ) -> GamedayReport:
        passed = sum(1 for r in experiment_results if r.get("passed", False))
        report = GamedayReport(
            gameday_date=time.time(),
            total_experiments=len(experiment_results),
            passed=passed,
            failed=len(experiment_results) - passed,
            new_findings=findings,
            remediation_items=remediations,
        )
        self._gameday_reports.append(report)
        return report

    def get_all_scheduled(self) -> list[ScheduledExperiment]:
        return list(self._scheduled.values())

    def get_gameday_reports(self) -> list[GamedayReport]:
        return list(self._gameday_reports)

    def get_overall_success_rate(self) -> float:
        experiments = list(self._scheduled.values())
        if not experiments:
            return 1.0
        rates = [e.success_rate() for e in experiments if e.run_count > 0]
        if not rates:
            return 1.0
        return sum(rates) / len(rates)
