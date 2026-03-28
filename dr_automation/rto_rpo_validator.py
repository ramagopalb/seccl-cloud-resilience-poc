"""
RTO/RPO compliance validator for disaster recovery testing.
Validates that failover operations meet SLA targets for wealthtech workloads.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RTORPOTarget:
    name: str
    rto_seconds: int
    rpo_seconds: int
    tier: str  # critical, standard, non-critical

    def is_critical(self) -> bool:
        return self.tier == "critical"


@dataclass
class DrTestResult:
    test_name: str
    target: RTORPOTarget
    actual_rto_seconds: float
    actual_rpo_seconds: float
    rto_pass: bool = field(init=False)
    rpo_pass: bool = field(init=False)
    overall_pass: bool = field(init=False)

    def __post_init__(self) -> None:
        self.rto_pass = self.actual_rto_seconds <= self.target.rto_seconds
        self.rpo_pass = self.actual_rpo_seconds <= self.target.rpo_seconds
        self.overall_pass = self.rto_pass and self.rpo_pass


class RTORPOValidator:
    """Validates RTO/RPO compliance for DR test scenarios."""

    # Standard wealthtech SLA tiers
    SECCL_TIERS = {
        "trading": RTORPOTarget("Trading API", rto_seconds=300, rpo_seconds=60, tier="critical"),
        "portfolio": RTORPOTarget("Portfolio Service", rto_seconds=600, rpo_seconds=120, tier="critical"),
        "reporting": RTORPOTarget("Reporting Service", rto_seconds=900, rpo_seconds=300, tier="standard"),
        "audit_log": RTORPOTarget("Audit Logging", rto_seconds=1800, rpo_seconds=60, tier="critical"),
    }

    def __init__(self, custom_targets: dict[str, RTORPOTarget] | None = None):
        self.targets = dict(self.SECCL_TIERS)
        if custom_targets:
            self.targets.update(custom_targets)
        self._test_results: list[DrTestResult] = []

    def validate_failover(self, service_name: str, actual_rto: float, actual_rpo: float) -> DrTestResult:
        if service_name not in self.targets:
            raise KeyError(f"No SLA target defined for service: {service_name}")
        result = DrTestResult(
            test_name=f"DR test - {service_name}",
            target=self.targets[service_name],
            actual_rto_seconds=actual_rto,
            actual_rpo_seconds=actual_rpo,
        )
        self._test_results.append(result)
        return result

    def get_compliance_summary(self) -> dict[str, Any]:
        if not self._test_results:
            return {"total": 0, "passed": 0, "failed": 0, "compliance_rate": 1.0}
        passed = sum(1 for r in self._test_results if r.overall_pass)
        total = len(self._test_results)
        return {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "compliance_rate": passed / total,
            "critical_failures": [
                r.test_name for r in self._test_results
                if not r.overall_pass and r.target.is_critical()
            ],
        }

    def get_rto_headroom(self, service_name: str, actual_rto: float) -> float:
        """Return headroom as fraction: 1.0 = at limit, >1.0 = exceeded."""
        target = self.targets[service_name]
        return actual_rto / target.rto_seconds

    def get_rpo_headroom(self, service_name: str, actual_rpo: float) -> float:
        target = self.targets[service_name]
        return actual_rpo / target.rpo_seconds

    def add_custom_target(self, service_name: str, rto_seconds: int, rpo_seconds: int, tier: str = "standard") -> None:
        self.targets[service_name] = RTORPOTarget(service_name, rto_seconds, rpo_seconds, tier)

    def get_all_results(self) -> list[DrTestResult]:
        return list(self._test_results)

    def reset(self) -> None:
        self._test_results.clear()


class DrTestScheduler:
    """Schedules and tracks regular DR tests to ensure ongoing compliance."""

    def __init__(self, test_frequency_days: int = 30):
        self.test_frequency_days = test_frequency_days
        self._scheduled_tests: list[dict[str, Any]] = []
        self._completed_tests: list[dict[str, Any]] = []

    def schedule_test(self, test_name: str, services: list[str], test_type: str = "tabletop") -> dict[str, Any]:
        test = {
            "name": test_name,
            "services": services,
            "type": test_type,
            "scheduled_at": time.time(),
            "status": "scheduled",
        }
        self._scheduled_tests.append(test)
        return test

    def complete_test(self, test_name: str, results: dict[str, Any]) -> dict[str, Any]:
        test = next((t for t in self._scheduled_tests if t["name"] == test_name), None)
        if not test:
            raise ValueError(f"No scheduled test: {test_name}")
        completed = {**test, "completed_at": time.time(), "results": results, "status": "completed"}
        self._completed_tests.append(completed)
        self._scheduled_tests = [t for t in self._scheduled_tests if t["name"] != test_name]
        return completed

    def get_pending_tests(self) -> list[dict[str, Any]]:
        return list(self._scheduled_tests)

    def get_completed_tests(self) -> list[dict[str, Any]]:
        return list(self._completed_tests)

    def days_since_last_test(self) -> float | None:
        if not self._completed_tests:
            return None
        last = max(self._completed_tests, key=lambda t: t["completed_at"])
        return (time.time() - last["completed_at"]) / 86400

    def is_test_overdue(self) -> bool:
        days = self.days_since_last_test()
        if days is None:
            return True
        return days > self.test_frequency_days
