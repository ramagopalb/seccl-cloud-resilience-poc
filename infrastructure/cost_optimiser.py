"""
FinOps cost optimisation tooling for AWS infrastructure.
Provides EC2 rightsizing recommendations, Spot instance strategies,
cost anomaly detection, and Savings Plans analysis.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class InstanceFamily(Enum):
    T_SERIES = "t"  # burstable
    M_SERIES = "m"  # general purpose
    C_SERIES = "c"  # compute optimised
    R_SERIES = "r"  # memory optimised


@dataclass
class EC2InstanceMetrics:
    instance_id: str
    instance_type: str
    avg_cpu_percent: float
    avg_memory_percent: float
    monthly_cost_usd: float
    region: str
    environment: str
    workload_type: str  # batch, web, database, worker

    def is_overprovisioned(self) -> bool:
        return self.avg_cpu_percent < 20 and self.avg_memory_percent < 30

    def is_underprovisioned(self) -> bool:
        return self.avg_cpu_percent > 80 or self.avg_memory_percent > 85


@dataclass
class RightsizingRecommendation:
    instance_id: str
    current_type: str
    recommended_type: str
    current_monthly_cost: float
    projected_monthly_cost: float
    estimated_monthly_savings: float
    confidence: str  # high, medium, low
    rationale: str

    @property
    def savings_percentage(self) -> float:
        if self.current_monthly_cost == 0:
            return 0.0
        return (self.estimated_monthly_savings / self.current_monthly_cost) * 100


class EC2RightsizingEngine:
    """Analyses EC2 utilisation and generates rightsizing recommendations."""

    # Approximate monthly costs for common instance types (eu-west-1)
    INSTANCE_COSTS = {
        "t3.micro": 8.5, "t3.small": 17.0, "t3.medium": 34.0, "t3.large": 68.0,
        "m5.large": 87.0, "m5.xlarge": 174.0, "m5.2xlarge": 348.0,
        "c5.large": 78.0, "c5.xlarge": 156.0, "c5.2xlarge": 312.0,
        "r5.large": 115.0, "r5.xlarge": 230.0,
    }

    def analyse(self, instance: EC2InstanceMetrics) -> RightsizingRecommendation | None:
        if not instance.is_overprovisioned():
            return None

        current_parts = instance.instance_type.split(".")
        if len(current_parts) != 2:
            return None

        family, size = current_parts
        downsizes = {
            "xlarge": "large", "2xlarge": "xlarge", "large": "medium", "medium": "small"
        }
        if size not in downsizes:
            return None

        recommended = f"{family}.{downsizes[size]}"
        current_cost = self.INSTANCE_COSTS.get(instance.instance_type, instance.monthly_cost_usd)
        projected_cost = self.INSTANCE_COSTS.get(recommended, current_cost * 0.5)
        savings = current_cost - projected_cost

        return RightsizingRecommendation(
            instance_id=instance.instance_id,
            current_type=instance.instance_type,
            recommended_type=recommended,
            current_monthly_cost=current_cost,
            projected_monthly_cost=projected_cost,
            estimated_monthly_savings=savings,
            confidence="high" if instance.avg_cpu_percent < 10 else "medium",
            rationale=f"Avg CPU {instance.avg_cpu_percent:.1f}%, Avg Memory {instance.avg_memory_percent:.1f}% — overprovisioned",
        )

    def analyse_fleet(self, instances: list[EC2InstanceMetrics]) -> list[RightsizingRecommendation]:
        recommendations = []
        for instance in instances:
            rec = self.analyse(instance)
            if rec:
                recommendations.append(rec)
        return recommendations

    def total_savings(self, recommendations: list[RightsizingRecommendation]) -> float:
        return sum(r.estimated_monthly_savings for r in recommendations)


@dataclass
class SpotStrategy:
    workload_name: str
    instance_families: list[str]
    on_demand_fallback_percentage: int
    interruption_handler: str  # drain, checkpoint, restart
    max_price_per_hour: float | None = None
    estimated_savings_percent: int = 60

    def is_safe_for_stateless(self) -> bool:
        return self.interruption_handler in ("drain", "restart") and self.on_demand_fallback_percentage >= 20


@dataclass
class CostAnomaly:
    service: str
    expected_daily_cost: float
    actual_daily_cost: float
    anomaly_date: str
    percentage_over_budget: float
    root_cause: str = ""
    is_investigated: bool = False

    def is_significant(self, threshold_percent: float = 20.0) -> bool:
        return self.percentage_over_budget > threshold_percent


class CostAnomalyDetector:
    """Detects and tracks AWS cost anomalies for FinOps visibility."""

    def __init__(self, anomaly_threshold_percent: float = 20.0):
        self.threshold = anomaly_threshold_percent
        self._anomalies: list[CostAnomaly] = []
        self._baselines: dict[str, float] = {}

    def set_baseline(self, service: str, expected_daily_cost: float) -> None:
        self._baselines[service] = expected_daily_cost

    def check(self, service: str, actual_cost: float, date: str) -> CostAnomaly | None:
        if service not in self._baselines:
            return None
        expected = self._baselines[service]
        if expected == 0:
            return None
        pct_over = ((actual_cost - expected) / expected) * 100
        if pct_over > self.threshold:
            anomaly = CostAnomaly(
                service=service,
                expected_daily_cost=expected,
                actual_daily_cost=actual_cost,
                anomaly_date=date,
                percentage_over_budget=pct_over,
            )
            self._anomalies.append(anomaly)
            return anomaly
        return None

    def get_open_anomalies(self) -> list[CostAnomaly]:
        return [a for a in self._anomalies if not a.is_investigated]

    def get_all_anomalies(self) -> list[CostAnomaly]:
        return list(self._anomalies)

    def total_overspend(self) -> float:
        return sum(a.actual_daily_cost - a.expected_daily_cost for a in self._anomalies)


@dataclass
class SavingsPlanRecommendation:
    plan_type: str  # Compute, EC2 Instance, SageMaker
    hourly_commitment: float
    estimated_monthly_savings: float
    break_even_months: float
    coverage_percent: float
    recommendation_rationale: str

    @property
    def annual_savings(self) -> float:
        return self.estimated_monthly_savings * 12


class FinOpsReporter:
    """Generates FinOps summary reports for cost visibility."""

    def __init__(
        self,
        rightsizing_engine: EC2RightsizingEngine,
        anomaly_detector: CostAnomalyDetector,
    ):
        self.rightsizing = rightsizing_engine
        self.anomaly_detector = anomaly_detector

    def generate_monthly_report(
        self,
        instances: list[EC2InstanceMetrics],
        total_monthly_spend: float,
    ) -> dict[str, Any]:
        recommendations = self.rightsizing.analyse_fleet(instances)
        total_savings = self.rightsizing.total_savings(recommendations)
        anomalies = self.anomaly_detector.get_open_anomalies()
        overspend = self.anomaly_detector.total_overspend()

        return {
            "total_monthly_spend_usd": total_monthly_spend,
            "rightsizing": {
                "instances_analysed": len(instances),
                "recommendations_count": len(recommendations),
                "potential_monthly_savings_usd": round(total_savings, 2),
                "savings_percentage": round((total_savings / total_monthly_spend * 100) if total_monthly_spend > 0 else 0, 1),
            },
            "anomalies": {
                "open_count": len(anomalies),
                "total_overspend_usd": round(overspend, 2),
                "significant_anomalies": [
                    a.service for a in anomalies if a.is_significant()
                ],
            },
        }
