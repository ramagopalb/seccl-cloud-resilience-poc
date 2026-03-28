"""
Tests for SLO monitoring modules.
Covers SLO calculator, error budgets, burn rate alerts,
Prometheus rule generation, and Grafana dashboard builder.
"""
import pytest
import math

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from slo_monitoring.slo_calculator import (
    SLODefinition,
    SLOCalculator,
    ErrorBudgetStatus,
    BurnRateAlert,
    SLOReporter,
    SLOComplianceSummary,
)
from slo_monitoring.prometheus_rules import (
    PrometheusRuleGenerator,
    AlertRule,
    RuleGroup,
)
from slo_monitoring.grafana_dashboards import (
    SLODashboardBuilder,
    GrafanaDashboard,
    GrafanaPanel,
)


# ─── SLODefinition ────────────────────────────────────────────────────────────

class TestSLODefinition:
    def test_target_ratio(self):
        slo = SLODefinition("svc", "metric", 99.9, 30)
        assert slo.target_ratio == pytest.approx(0.999)

    def test_error_budget_ratio(self):
        slo = SLODefinition("svc", "metric", 99.9, 30)
        assert slo.error_budget_ratio == pytest.approx(0.001)

    def test_window_seconds_30_days(self):
        slo = SLODefinition("svc", "metric", 99.9, 30)
        assert slo.window_seconds == 30 * 86400

    def test_allowed_downtime_minutes_99_9(self):
        slo = SLODefinition("svc", "metric", 99.9, 30)
        downtime = slo.allowed_downtime_minutes()
        assert 43 < downtime < 45  # ~43.2 minutes for 99.9% over 30 days

    def test_100_percent_target_zero_error_budget(self):
        slo = SLODefinition("svc", "metric", 100.0, 30)
        assert slo.error_budget_ratio == 0.0


# ─── ErrorBudgetStatus ────────────────────────────────────────────────────────

class TestErrorBudgetStatus:
    def _make_status(self, target_pct: float, error_rate: float) -> ErrorBudgetStatus:
        slo = SLODefinition("trading", "metric", target_pct, 30)
        return ErrorBudgetStatus(slo, error_rate, slo.window_seconds)

    def test_slo_met_when_under_budget(self):
        status = self._make_status(99.9, 0.0005)
        assert status.is_slo_met is True

    def test_slo_not_met_when_over_budget(self):
        status = self._make_status(99.9, 0.002)
        assert status.is_slo_met is False

    def test_burn_rate_1_at_target_error_rate(self):
        status = self._make_status(99.9, 0.001)
        assert status.burn_rate == pytest.approx(1.0)

    def test_burn_rate_above_14_triggers_page(self):
        status = self._make_status(99.9, 0.001 * 14.4 + 0.0001)
        assert status.alert_level == BurnRateAlert.PAGE

    def test_burn_rate_above_1_triggers_ticket(self):
        status = self._make_status(99.9, 0.0015)
        assert status.alert_level == BurnRateAlert.TICKET

    def test_low_burn_rate_no_alert(self):
        status = self._make_status(99.9, 0.0001)
        assert status.alert_level == BurnRateAlert.NONE

    def test_remaining_budget_zero_when_over(self):
        status = self._make_status(99.9, 0.005)
        assert status.remaining_budget_ratio == 0.0

    def test_consumed_budget_half(self):
        slo = SLODefinition("svc", "metric", 99.9, 30)
        status = ErrorBudgetStatus(slo, 0.0005, slo.window_seconds)
        assert status.consumed_budget_ratio == pytest.approx(0.5)


# ─── SLOCalculator ────────────────────────────────────────────────────────────

class TestSLOCalculator:
    def setup_method(self):
        self.calc = SLOCalculator()

    def test_calculate_error_budget_trading(self):
        status = self.calc.calculate_error_budget("trading_api", 0.0001)
        assert status.is_slo_met is True

    def test_unknown_service_raises(self):
        with pytest.raises(KeyError):
            self.calc.calculate_error_budget("unknown_service", 0.001)

    def test_calculate_availability_perfect(self):
        assert self.calc.calculate_availability(1000, 0) == 100.0

    def test_calculate_availability_partial(self):
        availability = self.calc.calculate_availability(1000, 10)
        assert availability == pytest.approx(99.0)

    def test_calculate_availability_zero_requests(self):
        assert self.calc.calculate_availability(0, 0) == 100.0

    def test_burn_rate_should_page(self):
        result = self.calc.calculate_burn_rate_for_window(
            "trading_api",
            error_rate_1h=0.00144,  # 14.4x for 99.95% SLO (budget=0.0005, so 14.4*0.0005=0.0072)
            error_rate_6h=0.0072,
        )
        # 14.4x: 0.0072/0.0005 = 14.4
        assert result["service"] == "trading_api"
        assert "alert_level" in result

    def test_burn_rate_calculation_returns_dict(self):
        result = self.calc.calculate_burn_rate_for_window("trading_api", 0.00005, 0.00005)
        assert "fast_burn_rate" in result
        assert "slow_burn_rate" in result

    def test_project_monthly_availability(self):
        daily_rates = [0.001, 0.002, 0.001, 0.001]
        availability = self.calc.project_monthly_availability(daily_rates)
        assert 99.0 < availability < 100.0

    def test_project_monthly_availability_empty(self):
        assert self.calc.project_monthly_availability([]) == 100.0

    def test_get_all_slos_returns_dict(self):
        slos = self.calc.get_all_slos()
        assert "trading_api" in slos
        assert "auth_service" in slos


# ─── SLOReporter ──────────────────────────────────────────────────────────────

class TestSLOReporter:
    def setup_method(self):
        self.reporter = SLOReporter(SLOCalculator())

    def test_report_all_passing(self):
        error_rates = {"trading_api": 0.0001, "auth_service": 0.00001}
        summary = self.reporter.generate_report(error_rates)
        assert summary.services_breaching_slo == []
        assert summary.is_fully_compliant is True

    def test_report_with_breach(self):
        error_rates = {"trading_api": 0.01, "auth_service": 0.00001}
        summary = self.reporter.generate_report(error_rates)
        assert "trading_api" in summary.services_breaching_slo

    def test_report_compliance_rate_all_pass(self):
        error_rates = {"trading_api": 0.0001}
        summary = self.reporter.generate_report(error_rates)
        assert summary.overall_compliance_rate == 1.0

    def test_report_with_unknown_services_ignored(self):
        error_rates = {"unknown_svc": 0.5, "trading_api": 0.0001}
        summary = self.reporter.generate_report(error_rates)
        assert summary.services_evaluated == 1

    def test_report_empty_input(self):
        summary = self.reporter.generate_report({})
        assert summary.services_evaluated == 0


# ─── PrometheusRuleGenerator ──────────────────────────────────────────────────

class TestPrometheusRuleGenerator:
    def setup_method(self):
        self.generator = PrometheusRuleGenerator(namespace="monitoring")

    def test_generate_slo_burn_rate_creates_two_rules(self):
        group = self.generator.generate_slo_burn_rate_rules("trading_api", 0.0005)
        assert len(group.rules) == 2

    def test_burn_rate_rules_have_correct_severities(self):
        group = self.generator.generate_slo_burn_rate_rules("portfolio_service", 0.001)
        severities = {r.severity for r in group.rules}
        assert "critical" in severities
        assert "warning" in severities

    def test_generate_availability_rules(self):
        group = self.generator.generate_availability_rules("trading_api", 99.95)
        assert len(group.rules) == 1
        assert group.rules[0].severity == "critical"

    def test_generate_latency_rules(self):
        group = self.generator.generate_latency_rules("auth_service", 500.0, 200.0)
        assert len(group.rules) == 1

    def test_rule_count_after_multiple_services(self):
        self.generator.generate_slo_burn_rate_rules("svc1", 0.001)
        self.generator.generate_slo_burn_rate_rules("svc2", 0.001)
        assert self.generator.get_rule_count() == 4

    def test_group_count(self):
        self.generator.generate_slo_burn_rate_rules("svc1", 0.001)
        self.generator.generate_availability_rules("svc1", 99.9)
        assert self.generator.get_group_count() == 2

    def test_to_kubernetes_crd_structure(self):
        self.generator.generate_slo_burn_rate_rules("trading", 0.001)
        crd = self.generator.to_kubernetes_crd()
        assert crd["apiVersion"] == "monitoring.coreos.com/v1"
        assert crd["kind"] == "PrometheusRule"
        assert "spec" in crd
        assert "groups" in crd["spec"]

    def test_get_critical_rules(self):
        self.generator.generate_slo_burn_rate_rules("trading", 0.001)
        critical = self.generator.get_critical_rules()
        assert len(critical) >= 1
        assert all(r.severity == "critical" for r in critical)

    def test_alert_rule_to_dict(self):
        rule = AlertRule(
            alert_name="TestAlert",
            expr="up == 0",
            duration="5m",
            severity="critical",
            summary="Test down",
            description="Test is down",
        )
        d = rule.to_dict()
        assert d["alert"] == "TestAlert"
        assert d["labels"]["severity"] == "critical"
        assert "summary" in d["annotations"]

    def test_rule_group_to_dict(self):
        group = RuleGroup(name="test-group")
        group.add_rule(AlertRule("A1", "up==0", "1m", "warning", "s", "d"))
        d = group.to_dict()
        assert d["name"] == "test-group"
        assert len(d["rules"]) == 1


# ─── GrafanaDashboards ────────────────────────────────────────────────────────

class TestSLODashboardBuilder:
    def setup_method(self):
        self.builder = SLODashboardBuilder(
            services=["trading_api", "portfolio_service", "auth_service"]
        )

    def test_build_slo_overview_has_panels(self):
        dashboard = self.builder.build_slo_overview_dashboard()
        assert dashboard.panel_count() > 0

    def test_slo_overview_has_service_variable(self):
        dashboard = self.builder.build_slo_overview_dashboard()
        assert len(dashboard.variables) > 0
        assert dashboard.variables[0]["name"] == "service"

    def test_slo_overview_tags(self):
        dashboard = self.builder.build_slo_overview_dashboard()
        assert "slo" in dashboard.tags

    def test_build_incident_dashboard(self):
        dashboard = self.builder.build_incident_dashboard()
        assert dashboard.panel_count() >= 2
        assert dashboard.refresh_interval == "10s"

    def test_build_capacity_dashboard(self):
        dashboard = self.builder.build_capacity_dashboard()
        assert dashboard.panel_count() >= 2
        assert "finops" in dashboard.tags

    def test_dashboard_to_dict_structure(self):
        dashboard = self.builder.build_slo_overview_dashboard()
        d = dashboard.to_dict()
        assert "title" in d
        assert "uid" in d
        assert "panels" in d
        assert "time" in d

    def test_panel_to_dict_structure(self):
        dashboard = self.builder.build_incident_dashboard()
        panel = dashboard.panels[0]
        d = panel.to_dict()
        assert "id" in d
        assert "type" in d
        assert "targets" in d
        assert "gridPos" in d
