"""
SLO/SLA calculator for wealthtech services.
Computes error budgets, burn rates, and compliance windows
using Prometheus-compatible time series data.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class BurnRateAlert(Enum):
    PAGE = "page"       # High burn rate — page on-call immediately
    TICKET = "ticket"   # Medium burn rate — create ticket
    NONE = "none"       # Acceptable burn rate


@dataclass
class SLODefinition:
    service: str
    metric_name: str
    target_percentage: float   # e.g. 99.9
    window_days: int = 30

    @property
    def target_ratio(self) -> float:
        return self.target_percentage / 100.0

    @property
    def error_budget_ratio(self) -> float:
        return 1.0 - self.target_ratio

    @property
    def window_seconds(self) -> int:
        return self.window_days * 86400

    def allowed_downtime_minutes(self) -> float:
        return (1.0 - self.target_ratio) * self.window_days * 24 * 60


@dataclass
class ErrorBudgetStatus:
    slo: SLODefinition
    current_error_rate: float
    window_seconds: int
    consumed_budget_ratio: float = field(init=False)
    remaining_budget_ratio: float = field(init=False)
    burn_rate: float = field(init=False)
    alert_level: BurnRateAlert = field(init=False)

    def __post_init__(self) -> None:
        self.consumed_budget_ratio = self.current_error_rate / self.slo.error_budget_ratio
        self.remaining_budget_ratio = max(0.0, 1.0 - self.consumed_budget_ratio)
        self.burn_rate = self.current_error_rate / self.slo.error_budget_ratio
        self.alert_level = self._calculate_alert_level()

    def _calculate_alert_level(self) -> BurnRateAlert:
        # Fast burn: >14x budget consumption rate = page
        # Slow burn: >1x budget consumption rate for long window = ticket
        if self.burn_rate >= 14.4:
            return BurnRateAlert.PAGE
        if self.burn_rate >= 1.0:
            return BurnRateAlert.TICKET
        return BurnRateAlert.NONE

    @property
    def is_slo_met(self) -> bool:
        return self.consumed_budget_ratio <= 1.0

    def time_to_exhaustion_hours(self) -> float | None:
        """How long until error budget is fully consumed at current burn rate."""
        if self.burn_rate <= 0:
            return None
        remaining_budget = self.remaining_budget_ratio * self.slo.error_budget_ratio
        if remaining_budget <= 0:
            return 0.0
        seconds_remaining = remaining_budget / self.current_error_rate * self.window_seconds if self.current_error_rate > 0 else float("inf")
        return seconds_remaining / 3600


class SLOCalculator:
    """Computes SLO compliance, error budgets, and burn rates."""

    # Standard Seccl SLO definitions
    SECCL_SLOS = {
        "trading_api": SLODefinition("trading_api", "http_request_error_rate", 99.95, 30),
        "portfolio_service": SLODefinition("portfolio_service", "http_request_error_rate", 99.9, 30),
        "auth_service": SLODefinition("auth_service", "http_request_error_rate", 99.99, 30),
        "reporting_api": SLODefinition("reporting_api", "http_request_error_rate", 99.5, 30),
        "data_pipeline": SLODefinition("data_pipeline", "job_success_rate", 99.0, 30),
    }

    def __init__(self, custom_slos: dict[str, SLODefinition] | None = None):
        self.slos = dict(self.SECCL_SLOS)
        if custom_slos:
            self.slos.update(custom_slos)

    def calculate_error_budget(self, service: str, current_error_rate: float) -> ErrorBudgetStatus:
        if service not in self.slos:
            raise KeyError(f"No SLO defined for service: {service}")
        slo = self.slos[service]
        return ErrorBudgetStatus(
            slo=slo,
            current_error_rate=current_error_rate,
            window_seconds=slo.window_seconds,
        )

    def calculate_availability(self, total_requests: int, error_requests: int) -> float:
        """Calculate availability as percentage."""
        if total_requests == 0:
            return 100.0
        return (1.0 - error_requests / total_requests) * 100.0

    def calculate_burn_rate_for_window(
        self,
        service: str,
        error_rate_1h: float,
        error_rate_6h: float,
        alert_window_hours: int = 1,
    ) -> dict[str, Any]:
        """
        Multi-window burn rate calculation (Google SRE book approach).
        Fast window (1h) + Slow window (6h) for high-precision alerting.
        """
        slo = self.slos[service]
        fast_burn = error_rate_1h / slo.error_budget_ratio
        slow_burn = error_rate_6h / slo.error_budget_ratio

        # Page if fast burn > 14.4x AND slow burn > 14.4x (2% budget in 1h)
        # Ticket if fast burn > 6x AND slow burn > 6x (5% budget in 6h)
        should_page = fast_burn > 14.4 and slow_burn > 14.4
        should_ticket = fast_burn > 6.0 and slow_burn > 6.0

        return {
            "service": service,
            "fast_burn_rate": fast_burn,
            "slow_burn_rate": slow_burn,
            "alert_level": BurnRateAlert.PAGE.value if should_page else (BurnRateAlert.TICKET.value if should_ticket else BurnRateAlert.NONE.value),
            "should_page": should_page,
            "should_ticket": should_ticket,
        }

    def project_monthly_availability(self, daily_error_rates: list[float]) -> float:
        """Project monthly SLO from daily error rate samples."""
        if not daily_error_rates:
            return 100.0
        avg_error = sum(daily_error_rates) / len(daily_error_rates)
        return (1.0 - avg_error) * 100.0

    def get_all_slos(self) -> dict[str, SLODefinition]:
        return dict(self.slos)


@dataclass
class SLOComplianceSummary:
    period_days: int
    services_evaluated: int
    services_meeting_slo: int
    services_breaching_slo: list[str]
    overall_compliance_rate: float
    total_error_budget_consumed: float

    @property
    def is_fully_compliant(self) -> bool:
        return self.services_meeting_slo == self.services_evaluated


class SLOReporter:
    """Generates SLO compliance reports for stakeholder visibility."""

    def __init__(self, calculator: SLOCalculator):
        self.calculator = calculator

    def generate_report(self, error_rates: dict[str, float]) -> SLOComplianceSummary:
        breaching = []
        budget_consumed_values = []

        for service, error_rate in error_rates.items():
            if service not in self.calculator.slos:
                continue
            status = self.calculator.calculate_error_budget(service, error_rate)
            if not status.is_slo_met:
                breaching.append(service)
            budget_consumed_values.append(status.consumed_budget_ratio)

        services_evaluated = len([s for s in error_rates if s in self.calculator.slos])
        avg_budget_consumed = (
            sum(budget_consumed_values) / len(budget_consumed_values)
            if budget_consumed_values else 0.0
        )

        return SLOComplianceSummary(
            period_days=30,
            services_evaluated=services_evaluated,
            services_meeting_slo=services_evaluated - len(breaching),
            services_breaching_slo=breaching,
            overall_compliance_rate=(
                (services_evaluated - len(breaching)) / services_evaluated
                if services_evaluated > 0 else 1.0
            ),
            total_error_budget_consumed=avg_budget_consumed,
        )
