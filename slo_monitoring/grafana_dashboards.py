"""
Grafana dashboard-as-code for Seccl SLO monitoring.
Generates Grafana dashboard JSON for SLO burn-rate, availability,
and error budget visualisations.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class GrafanaPanel:
    panel_id: int
    title: str
    panel_type: str  # graph, stat, gauge, table, heatmap
    datasource: str
    targets: list[dict[str, Any]]
    grid_pos: dict[str, int]
    options: dict[str, Any] = field(default_factory=dict)
    field_config: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.panel_id,
            "title": self.title,
            "type": self.panel_type,
            "datasource": self.datasource,
            "targets": self.targets,
            "gridPos": self.grid_pos,
            "options": self.options,
            "fieldConfig": self.field_config,
            "description": self.description,
        }


@dataclass
class GrafanaDashboard:
    title: str
    uid: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    panels: list[GrafanaPanel] = field(default_factory=list)
    time_from: str = "now-24h"
    time_to: str = "now"
    refresh_interval: str = "30s"
    variables: list[dict[str, Any]] = field(default_factory=list)

    def add_panel(self, panel: GrafanaPanel) -> None:
        self.panels.append(panel)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "uid": self.uid,
            "description": self.description,
            "tags": self.tags,
            "panels": [p.to_dict() for p in self.panels],
            "time": {"from": self.time_from, "to": self.time_to},
            "refresh": self.refresh_interval,
            "templating": {"list": self.variables},
            "schemaVersion": 36,
            "version": 1,
        }

    def panel_count(self) -> int:
        return len(self.panels)


class SLODashboardBuilder:
    """Builds Grafana SLO monitoring dashboards for Seccl wealthtech services."""

    DATASOURCE = "Prometheus"

    def __init__(self, services: list[str]):
        self.services = services
        self._panel_id_counter = 1

    def _next_id(self) -> int:
        pid = self._panel_id_counter
        self._panel_id_counter += 1
        return pid

    def build_slo_overview_dashboard(self) -> GrafanaDashboard:
        dashboard = GrafanaDashboard(
            title="Seccl SLO Overview",
            uid="seccl-slo-overview",
            description="Error budget and burn rate overview for all Seccl services",
            tags=["slo", "seccl", "reliability"],
        )

        # Service variable
        dashboard.variables.append({
            "name": "service",
            "type": "query",
            "datasource": self.DATASOURCE,
            "query": "label_values(http_requests_total, service)",
            "multi": True,
            "includeAll": True,
        })

        # Error budget gauge per service
        for i, service in enumerate(self.services):
            row = i // 4
            col = (i % 4) * 6
            dashboard.add_panel(GrafanaPanel(
                panel_id=self._next_id(),
                title=f"{service} Error Budget",
                panel_type="gauge",
                datasource=self.DATASOURCE,
                targets=[{
                    "expr": (
                        f"1 - clamp_min("
                        f"  rate(http_requests_total{{service='{service}',status=~'5..'}}[30d])"
                        f"  / rate(http_requests_total{{service='{service}'}}[30d])"
                        f", 0)"
                    ),
                    "legendFormat": service,
                }],
                grid_pos={"x": col, "y": row * 8, "w": 6, "h": 8},
                options={"reduceOptions": {"calcs": ["lastNotNull"]}, "orientation": "auto"},
                field_config={
                    "defaults": {
                        "min": 0, "max": 1,
                        "unit": "percentunit",
                        "thresholds": {
                            "steps": [
                                {"color": "red", "value": 0},
                                {"color": "yellow", "value": 0.5},
                                {"color": "green", "value": 0.75},
                            ]
                        },
                    }
                },
                description=f"Remaining error budget for {service} over 30-day window",
            ))

        # Burn rate time series
        dashboard.add_panel(GrafanaPanel(
            panel_id=self._next_id(),
            title="SLO Burn Rate (1h window)",
            panel_type="timeseries",
            datasource=self.DATASOURCE,
            targets=[
                {
                    "expr": (
                        f"rate(http_requests_total{{service=~'$service',status=~'5..'}}[1h])"
                        f" / rate(http_requests_total{{service=~'$service'}}[1h])"
                    ),
                    "legendFormat": "{{service}} 1h burn rate",
                }
            ],
            grid_pos={"x": 0, "y": 16, "w": 24, "h": 8},
            options={"tooltip": {"mode": "multi"}},
            description="Multi-service SLO burn rate over 1-hour rolling window",
        ))

        return dashboard

    def build_incident_dashboard(self) -> GrafanaDashboard:
        dashboard = GrafanaDashboard(
            title="Seccl Incident Response",
            uid="seccl-incident-response",
            description="Real-time incident visibility for on-call engineers",
            tags=["incident", "seccl", "oncall"],
            time_from="now-1h",
            refresh_interval="10s",
        )

        # Current error rate stat
        dashboard.add_panel(GrafanaPanel(
            panel_id=self._next_id(),
            title="Current Error Rate",
            panel_type="stat",
            datasource=self.DATASOURCE,
            targets=[{
                "expr": "sum(rate(http_requests_total{status=~'5..'}[5m])) / sum(rate(http_requests_total[5m]))",
                "legendFormat": "Error Rate",
            }],
            grid_pos={"x": 0, "y": 0, "w": 6, "h": 4},
            options={"colorMode": "background", "reduceOptions": {"calcs": ["lastNotNull"]}},
            field_config={
                "defaults": {
                    "unit": "percentunit",
                    "thresholds": {
                        "steps": [
                            {"color": "green", "value": 0},
                            {"color": "yellow", "value": 0.001},
                            {"color": "red", "value": 0.01},
                        ]
                    },
                }
            },
        ))

        # P99 latency
        dashboard.add_panel(GrafanaPanel(
            panel_id=self._next_id(),
            title="P99 Latency",
            panel_type="stat",
            datasource=self.DATASOURCE,
            targets=[{
                "expr": "histogram_quantile(0.99, sum(rate(http_request_duration_ms_bucket[5m])) by (le))",
                "legendFormat": "P99",
            }],
            grid_pos={"x": 6, "y": 0, "w": 6, "h": 4},
            field_config={"defaults": {"unit": "ms"}},
        ))

        return dashboard

    def build_capacity_dashboard(self) -> GrafanaDashboard:
        dashboard = GrafanaDashboard(
            title="Seccl Infrastructure Capacity",
            uid="seccl-capacity",
            description="EKS node utilisation, pod scaling, and cost visibility",
            tags=["capacity", "eks", "finops", "seccl"],
        )

        dashboard.add_panel(GrafanaPanel(
            panel_id=self._next_id(),
            title="EKS Node CPU Utilisation",
            panel_type="timeseries",
            datasource=self.DATASOURCE,
            targets=[{
                "expr": "100 - (avg by (node) (rate(node_cpu_seconds_total{mode='idle'}[5m])) * 100)",
                "legendFormat": "{{node}}",
            }],
            grid_pos={"x": 0, "y": 0, "w": 12, "h": 8},
        ))

        dashboard.add_panel(GrafanaPanel(
            panel_id=self._next_id(),
            title="HPA Replica Count",
            panel_type="timeseries",
            datasource=self.DATASOURCE,
            targets=[
                {
                    "expr": "kube_horizontalpodautoscaler_status_current_replicas",
                    "legendFormat": "{{namespace}}/{{horizontalpodautoscaler}}",
                }
            ],
            grid_pos={"x": 12, "y": 0, "w": 12, "h": 8},
        ))

        return dashboard
