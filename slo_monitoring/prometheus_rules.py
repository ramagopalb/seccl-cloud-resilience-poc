"""
Prometheus alerting rule generator for SLO burn-rate alerting.
Generates PrometheusRule CRDs in Kubernetes-compatible format
for wealthtech SLO monitoring.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AlertRule:
    alert_name: str
    expr: str
    duration: str
    severity: str
    summary: str
    description: str
    labels: dict[str, str] = field(default_factory=dict)
    annotations: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alert": self.alert_name,
            "expr": self.expr,
            "for": self.duration,
            "labels": {"severity": self.severity, **self.labels},
            "annotations": {
                "summary": self.summary,
                "description": self.description,
                **self.annotations,
            },
        }


@dataclass
class RuleGroup:
    name: str
    interval: str = "30s"
    rules: list[AlertRule] = field(default_factory=list)

    def add_rule(self, rule: AlertRule) -> None:
        self.rules.append(rule)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "interval": self.interval,
            "rules": [r.to_dict() for r in self.rules],
        }


class PrometheusRuleGenerator:
    """Generates Prometheus alerting rules for SLO burn-rate monitoring."""

    def __init__(self, namespace: str = "monitoring"):
        self.namespace = namespace
        self._groups: list[RuleGroup] = []

    def add_group(self, group: RuleGroup) -> None:
        self._groups.append(group)

    def generate_slo_burn_rate_rules(
        self,
        service: str,
        error_budget_ratio: float,
        metric: str = "http_requests_total",
    ) -> RuleGroup:
        """Generate multi-window burn rate alerting rules for a service."""
        group = RuleGroup(name=f"slo-{service}")

        # Fast burn: page immediately — 2% budget in 1h (14.4x burn rate)
        group.add_rule(AlertRule(
            alert_name=f"SLOBurnRateFast_{service}",
            expr=(
                f"(\n"
                f"  rate({metric}{{service='{service}',status=~'5..'}}[1h])\n"
                f"  / rate({metric}{{service='{service}'}}[1h])\n"
                f") > {error_budget_ratio * 14.4:.6f}"
            ),
            duration="2m",
            severity="critical",
            summary=f"High SLO error budget burn rate for {service}",
            description=(
                f"Service {service} is burning error budget at >14.4x rate. "
                f"At this rate, the entire error budget will be exhausted in ~50 minutes. "
                f"Immediate action required."
            ),
            labels={"service": service, "window": "1h"},
        ))

        # Slow burn: ticket — 5% budget in 6h (6x burn rate)
        group.add_rule(AlertRule(
            alert_name=f"SLOBurnRateSlow_{service}",
            expr=(
                f"(\n"
                f"  rate({metric}{{service='{service}',status=~'5..'}}[6h])\n"
                f"  / rate({metric}{{service='{service}'}}[6h])\n"
                f") > {error_budget_ratio * 6.0:.6f}"
            ),
            duration="15m",
            severity="warning",
            summary=f"Elevated SLO error budget burn rate for {service}",
            description=(
                f"Service {service} is burning error budget at >6x rate over 6 hours. "
                f"Create ticket to investigate and remediate."
            ),
            labels={"service": service, "window": "6h"},
        ))

        self._groups.append(group)
        return group

    def generate_availability_rules(self, service: str, target_availability: float) -> RuleGroup:
        group = RuleGroup(name=f"availability-{service}")
        threshold = 1.0 - target_availability / 100.0

        group.add_rule(AlertRule(
            alert_name=f"AvailabilityBreach_{service}",
            expr=(
                f"1 - (\n"
                f"  rate(http_requests_total{{service='{service}',status!~'5..'}}[5m])\n"
                f"  / rate(http_requests_total{{service='{service}'}}[5m])\n"
                f") > {threshold:.6f}"
            ),
            duration="5m",
            severity="critical",
            summary=f"Availability SLO breach for {service}",
            description=f"Service {service} availability has dropped below {target_availability}%.",
            labels={"service": service},
        ))

        self._groups.append(group)
        return group

    def generate_latency_rules(
        self,
        service: str,
        p99_threshold_ms: float,
        p50_threshold_ms: float,
    ) -> RuleGroup:
        group = RuleGroup(name=f"latency-{service}")

        group.add_rule(AlertRule(
            alert_name=f"LatencyP99High_{service}",
            expr=(
                f"histogram_quantile(0.99, "
                f"rate(http_request_duration_ms_bucket{{service='{service}'}}[5m])) "
                f"> {p99_threshold_ms}"
            ),
            duration="5m",
            severity="warning",
            summary=f"P99 latency high for {service}",
            description=f"Service {service} P99 latency exceeds {p99_threshold_ms}ms SLO target.",
            labels={"service": service, "quantile": "p99"},
        ))

        self._groups.append(group)
        return group

    def to_kubernetes_crd(self) -> dict[str, Any]:
        """Render as Kubernetes PrometheusRule CRD."""
        return {
            "apiVersion": "monitoring.coreos.com/v1",
            "kind": "PrometheusRule",
            "metadata": {
                "name": "seccl-slo-rules",
                "namespace": self.namespace,
                "labels": {
                    "app": "seccl-monitoring",
                    "release": "prometheus-operator",
                },
            },
            "spec": {
                "groups": [g.to_dict() for g in self._groups],
            },
        }

    def get_rule_count(self) -> int:
        return sum(len(g.rules) for g in self._groups)

    def get_group_count(self) -> int:
        return len(self._groups)

    def get_critical_rules(self) -> list[AlertRule]:
        critical = []
        for group in self._groups:
            critical.extend(r for r in group.rules if r.severity == "critical")
        return critical
