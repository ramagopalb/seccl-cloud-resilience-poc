"""
Automated DR runbook executor.
Codifies disaster recovery procedures as executable Python steps
with validation gates, rollback support, and audit logging.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ROLLED_BACK = "rolled_back"


@dataclass
class RunbookStep:
    step_id: str
    name: str
    description: str
    action: Callable[[], dict[str, Any]]
    validation: Callable[[dict[str, Any]], bool]
    rollback: Callable[[], None] | None = None
    timeout_seconds: int = 300
    status: StepStatus = field(default=StepStatus.PENDING, init=False)
    result: dict[str, Any] | None = field(default=None, init=False)
    started_at: float | None = field(default=None, init=False)
    completed_at: float | None = field(default=None, init=False)
    error: str | None = field(default=None, init=False)

    def duration_seconds(self) -> float | None:
        if self.started_at and self.completed_at:
            return self.completed_at - self.started_at
        return None


@dataclass
class RunbookExecution:
    runbook_name: str
    trigger_reason: str
    started_at: float = field(default_factory=time.time)
    completed_at: float | None = None
    steps: list[RunbookStep] = field(default_factory=list)
    overall_success: bool = False

    def total_duration(self) -> float | None:
        if self.started_at and self.completed_at:
            return self.completed_at - self.started_at
        return None

    def get_failed_steps(self) -> list[RunbookStep]:
        return [s for s in self.steps if s.status == StepStatus.FAILED]

    def get_passed_steps(self) -> list[RunbookStep]:
        return [s for s in self.steps if s.status == StepStatus.PASSED]


class DrRunbookExecutor:
    """Executes DR runbooks with step-by-step validation and audit logging."""

    def __init__(self, runbook_name: str, dry_run: bool = False):
        self.runbook_name = runbook_name
        self.dry_run = dry_run
        self._steps: list[RunbookStep] = []
        self._audit_log: list[dict[str, Any]] = []
        self._current_execution: RunbookExecution | None = None

    def add_step(self, step: RunbookStep) -> None:
        self._steps.append(step)

    def execute(self, trigger_reason: str = "manual") -> RunbookExecution:
        execution = RunbookExecution(
            runbook_name=self.runbook_name,
            trigger_reason=trigger_reason,
            steps=list(self._steps),
        )
        self._current_execution = execution
        self._audit("runbook_started", {"name": self.runbook_name, "dry_run": self.dry_run})

        all_passed = True
        for step in execution.steps:
            step.status = StepStatus.RUNNING
            step.started_at = time.time()
            self._audit("step_started", {"step": step.step_id, "name": step.name})

            try:
                if self.dry_run:
                    result = {"dry_run": True, "step": step.step_id}
                else:
                    result = step.action()
                step.result = result
                valid = step.validation(result)
                if valid:
                    step.status = StepStatus.PASSED
                    self._audit("step_passed", {"step": step.step_id})
                else:
                    step.status = StepStatus.FAILED
                    step.error = "Validation failed"
                    self._audit("step_failed", {"step": step.step_id, "reason": "validation"})
                    all_passed = False
                    break
            except Exception as exc:
                step.status = StepStatus.FAILED
                step.error = str(exc)
                self._audit("step_error", {"step": step.step_id, "error": str(exc)})
                all_passed = False
                break
            finally:
                step.completed_at = time.time()

        execution.completed_at = time.time()
        execution.overall_success = all_passed
        self._audit("runbook_completed", {"success": all_passed})
        return execution

    def rollback(self, execution: RunbookExecution) -> list[str]:
        """Roll back completed steps in reverse order."""
        rolled_back = []
        for step in reversed(execution.get_passed_steps()):
            if step.rollback:
                try:
                    step.rollback()
                    step.status = StepStatus.ROLLED_BACK
                    rolled_back.append(step.step_id)
                    self._audit("step_rolled_back", {"step": step.step_id})
                except Exception as exc:
                    self._audit("rollback_error", {"step": step.step_id, "error": str(exc)})
        return rolled_back

    def _audit(self, event_type: str, data: dict[str, Any]) -> None:
        self._audit_log.append({
            "timestamp": time.time(),
            "event": event_type,
            "data": data,
        })

    def get_audit_log(self) -> list[dict[str, Any]]:
        return list(self._audit_log)

    def get_step_count(self) -> int:
        return len(self._steps)


def build_seccl_dr_runbook() -> DrRunbookExecutor:
    """Build a standard Seccl DR runbook for region failover."""
    executor = DrRunbookExecutor("seccl-region-failover")

    def check_secondary_health_action() -> dict:
        return {"healthy": True, "region": "eu-west-2", "latency_ms": 45}

    def check_secondary_health_validate(result: dict) -> bool:
        return result.get("healthy", False)

    executor.add_step(RunbookStep(
        step_id="step-01",
        name="Verify secondary region health",
        description="Check that the secondary region (eu-west-2) is healthy and ready to receive traffic",
        action=check_secondary_health_action,
        validation=check_secondary_health_validate,
    ))

    def promote_aurora_action() -> dict:
        return {"status": "promoted", "new_primary": "eu-west-2", "rpo_seconds": 3.2}

    def promote_aurora_validate(result: dict) -> bool:
        return result.get("status") == "promoted" and result.get("rpo_seconds", 999) < 60

    executor.add_step(RunbookStep(
        step_id="step-02",
        name="Promote Aurora Global DB secondary",
        description="Promote eu-west-2 Aurora cluster to primary writer role",
        action=promote_aurora_action,
        validation=promote_aurora_validate,
        timeout_seconds=600,
    ))

    def update_route53_action() -> dict:
        return {"status": "updated", "active_region": "eu-west-2", "ttl": 30}

    def update_route53_validate(result: dict) -> bool:
        return result.get("status") == "updated"

    executor.add_step(RunbookStep(
        step_id="step-03",
        name="Update Route 53 failover routing",
        description="Switch Route 53 failover record to route traffic to eu-west-2",
        action=update_route53_action,
        validation=update_route53_validate,
    ))

    def validate_traffic_action() -> dict:
        return {"traffic_flowing": True, "error_rate": 0.001, "region": "eu-west-2"}

    def validate_traffic_validate(result: dict) -> bool:
        return result.get("traffic_flowing") and result.get("error_rate", 1) < 0.01

    executor.add_step(RunbookStep(
        step_id="step-04",
        name="Validate traffic in secondary region",
        description="Confirm application traffic is flowing correctly in eu-west-2",
        action=validate_traffic_action,
        validation=validate_traffic_validate,
    ))

    return executor
