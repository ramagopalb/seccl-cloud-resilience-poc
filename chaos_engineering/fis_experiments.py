"""
AWS Fault Injection Simulator (FIS) experiment builder and manager.
Creates structured chaos experiments for wealthtech infrastructure
resilience validation — AZ failure, CPU stress, network latency injection.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ExperimentStatus(Enum):
    DRAFT = "draft"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


class FaultType(Enum):
    AZ_FAILURE = "az_failure"
    CPU_STRESS = "cpu_stress"
    MEMORY_STRESS = "memory_stress"
    NETWORK_LATENCY = "network_latency"
    NETWORK_PACKET_LOSS = "network_packet_loss"
    POD_TERMINATION = "pod_termination"
    RDS_FAILOVER = "rds_failover"
    DEPENDENCY_TIMEOUT = "dependency_timeout"


@dataclass
class FisAction:
    action_id: str
    fault_type: FaultType
    parameters: dict[str, Any]
    target_resource: str
    duration_seconds: int
    description: str = ""


@dataclass
class FisStopCondition:
    source: str  # cloudwatch or none
    value: str   # alarm ARN or ""


@dataclass
class FisExperiment:
    name: str
    description: str
    hypothesis: str
    actions: list[FisAction] = field(default_factory=list)
    stop_conditions: list[FisStopCondition] = field(default_factory=list)
    status: ExperimentStatus = ExperimentStatus.DRAFT
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None
    results: dict[str, Any] = field(default_factory=dict)

    def add_action(self, action: FisAction) -> None:
        self.actions.append(action)

    def add_stop_condition(self, condition: FisStopCondition) -> None:
        self.stop_conditions.append(condition)

    def is_valid(self) -> bool:
        return bool(self.actions) and bool(self.hypothesis)

    def duration_seconds(self) -> float | None:
        if self.started_at and self.completed_at:
            return self.completed_at - self.started_at
        return None


class FisExperimentBuilder:
    """Builder for AWS FIS chaos experiments following hypothesis-driven approach."""

    def __init__(self, experiment_name: str):
        self.experiment = FisExperiment(
            name=experiment_name,
            description="",
            hypothesis="",
        )

    def with_description(self, description: str) -> "FisExperimentBuilder":
        self.experiment.description = description
        return self

    def with_hypothesis(self, hypothesis: str) -> "FisExperimentBuilder":
        self.experiment.hypothesis = hypothesis
        return self

    def inject_az_failure(self, az: str, affected_services: list[str], duration_seconds: int = 300) -> "FisExperimentBuilder":
        self.experiment.add_action(FisAction(
            action_id=f"az-failure-{az}",
            fault_type=FaultType.AZ_FAILURE,
            parameters={"availability_zone": az, "services": affected_services},
            target_resource=f"aws:ec2:availability-zone/{az}",
            duration_seconds=duration_seconds,
            description=f"Simulate AZ {az} failure affecting {len(affected_services)} services",
        ))
        return self

    def inject_cpu_stress(self, target_asg: str, cpu_percent: int, duration_seconds: int = 180) -> "FisExperimentBuilder":
        self.experiment.add_action(FisAction(
            action_id=f"cpu-stress-{target_asg}",
            fault_type=FaultType.CPU_STRESS,
            parameters={"cpu_percent": cpu_percent, "target_asg": target_asg},
            target_resource=f"aws:ec2:autoscaling-group/{target_asg}",
            duration_seconds=duration_seconds,
            description=f"CPU stress at {cpu_percent}% on {target_asg}",
        ))
        return self

    def inject_network_latency(self, target: str, latency_ms: int, jitter_ms: int = 10, duration_seconds: int = 120) -> "FisExperimentBuilder":
        self.experiment.add_action(FisAction(
            action_id=f"network-latency-{target}",
            fault_type=FaultType.NETWORK_LATENCY,
            parameters={"latency_ms": latency_ms, "jitter_ms": jitter_ms, "target": target},
            target_resource=target,
            duration_seconds=duration_seconds,
            description=f"Inject {latency_ms}ms latency (±{jitter_ms}ms) on {target}",
        ))
        return self

    def inject_pod_termination(self, namespace: str, label_selector: str, percentage: int = 50, duration_seconds: int = 60) -> "FisExperimentBuilder":
        self.experiment.add_action(FisAction(
            action_id=f"pod-termination-{namespace}",
            fault_type=FaultType.POD_TERMINATION,
            parameters={"namespace": namespace, "label_selector": label_selector, "percentage": percentage},
            target_resource=f"aws:eks:pod/{namespace}",
            duration_seconds=duration_seconds,
            description=f"Terminate {percentage}% of pods in {namespace} matching {label_selector}",
        ))
        return self

    def with_cloudwatch_stop_condition(self, alarm_arn: str) -> "FisExperimentBuilder":
        self.experiment.add_stop_condition(FisStopCondition(
            source="aws:cloudwatch:alarm",
            value=alarm_arn,
        ))
        return self

    def build(self) -> FisExperiment:
        if not self.experiment.is_valid():
            raise ValueError("Experiment must have at least one action and a hypothesis")
        self.experiment.status = ExperimentStatus.READY
        return self.experiment


class ChaosExperimentRunner:
    """Simulates running FIS experiments and collecting results."""

    def __init__(self):
        self._experiments: list[FisExperiment] = []
        self._findings: list[dict[str, Any]] = []

    def register(self, experiment: FisExperiment) -> None:
        self._experiments.append(experiment)

    def run(self, experiment: FisExperiment, simulate_success: bool = True) -> dict[str, Any]:
        experiment.status = ExperimentStatus.RUNNING
        experiment.started_at = time.time()

        results = {
            "experiment_name": experiment.name,
            "actions_executed": len(experiment.actions),
            "hypothesis_validated": simulate_success,
            "slo_maintained": simulate_success,
            "findings": [],
        }

        if not simulate_success:
            results["findings"].append({
                "severity": "high",
                "description": "SLO breach detected during experiment",
                "remediation": "Increase replica count and add circuit breaker",
            })
            self._findings.extend(results["findings"])

        experiment.results = results
        experiment.status = ExperimentStatus.COMPLETED
        experiment.completed_at = time.time()
        return results

    def get_all_findings(self) -> list[dict[str, Any]]:
        return list(self._findings)

    def get_experiment_count(self) -> int:
        return len(self._experiments)

    def get_completed_count(self) -> int:
        return sum(1 for e in self._experiments if e.status == ExperimentStatus.COMPLETED)


def build_seccl_experiment_library() -> list[FisExperiment]:
    """Build the standard Seccl chaos experiment library."""
    experiments = []

    # Experiment 1: AZ failure
    experiments.append(
        FisExperimentBuilder("seccl-az-failure-eu-west-1a")
        .with_description("Simulate loss of eu-west-1a availability zone")
        .with_hypothesis("When eu-west-1a fails, traffic automatically routes to eu-west-1b/1c within 60 seconds with <1% error rate")
        .inject_az_failure("eu-west-1a", ["trading-api", "portfolio-service", "auth-service"], 300)
        .with_cloudwatch_stop_condition("arn:aws:cloudwatch:eu-west-1:123456789:alarm:seccl-critical-error-rate")
        .build()
    )

    # Experiment 2: CPU stress on trading API
    experiments.append(
        FisExperimentBuilder("seccl-trading-api-cpu-stress")
        .with_description("CPU stress test on trading API nodes")
        .with_hypothesis("When trading API nodes are under 90% CPU, HPA scales out within 3 minutes and P99 latency stays <500ms")
        .inject_cpu_stress("seccl-trading-api-asg", cpu_percent=90, duration_seconds=180)
        .build()
    )

    # Experiment 3: Network latency to Aurora
    experiments.append(
        FisExperimentBuilder("seccl-aurora-network-latency")
        .with_description("Network latency injection between application tier and Aurora DB")
        .with_hypothesis("When 200ms latency is injected to Aurora, connection pool handles degradation gracefully with no transaction failures")
        .inject_network_latency("aurora-cluster.eu-west-1.rds.amazonaws.com", latency_ms=200, jitter_ms=50, duration_seconds=120)
        .build()
    )

    # Experiment 4: Pod termination in portfolio service
    experiments.append(
        FisExperimentBuilder("seccl-portfolio-pod-chaos")
        .with_description("Random pod termination in portfolio service namespace")
        .with_hypothesis("When 50% of portfolio service pods are terminated, Kubernetes reschedules within 90 seconds with zero data loss")
        .inject_pod_termination("portfolio", "app=portfolio-service", percentage=50, duration_seconds=60)
        .build()
    )

    return experiments
