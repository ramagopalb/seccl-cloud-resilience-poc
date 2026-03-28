# Seccl Cloud Resilience POC

A production-grade cloud resilience and SRE automation platform built for wealthtech/fintech environments. Demonstrates multi-region AWS disaster recovery automation, chaos engineering, SLO monitoring, and infrastructure reliability patterns relevant to Seccl's Senior DevOps Engineer - Cloud Resilience role.

## Architecture Overview

```
seccl-cloud-resilience-poc/
├── dr_automation/          # Multi-region disaster recovery automation
│   ├── failover.py         # Route 53 + Aurora Global DB failover orchestration
│   ├── rto_rpo_validator.py # RTO/RPO compliance testing
│   └── dr_runbook.py       # Automated DR runbook executor
├── chaos_engineering/      # Chaos experiment framework
│   ├── fis_experiments.py  # AWS Fault Injection Simulator experiment builder
│   ├── experiment_scheduler.py # Gameday scheduling automation
│   └── failure_modes.py    # Failure mode catalogue and remediation
├── slo_monitoring/         # SLO/SLA instrumentation
│   ├── slo_calculator.py   # Error budget and burn rate calculations
│   ├── prometheus_rules.py # Prometheus alerting rule generator
│   └── grafana_dashboards.py # Grafana dashboard-as-code
├── infrastructure/         # IaC and reliability tooling
│   ├── terraform_validator.py # Terraform plan drift detection
│   ├── eks_reliability.py  # EKS PDB/HPA/Velero reliability checks
│   └── cost_optimiser.py   # FinOps analysis and rightsizing
└── tests/
    ├── test_dr_automation.py
    ├── test_chaos_engineering.py
    ├── test_slo_monitoring.py
    └── test_infrastructure.py
```

## Key Capabilities

- **Multi-Region DR**: Automated Route 53 failover, Aurora Global DB promotion, S3 CRR validation
- **Chaos Engineering**: AWS FIS experiment library with gameday scheduling and failure documentation
- **SLO Platform**: Prometheus-based SLO calculation, burn-rate alerting, error budget tracking
- **EKS Reliability**: PodDisruptionBudget enforcement, HPA tuning, Velero backup/restore automation
- **FinOps**: EC2 rightsizing, Spot interruption handling, cost anomaly detection

## Tech Stack

- **Cloud**: AWS (EC2, EKS, RDS Aurora, Route 53, S3, Lambda, FIS, CloudWatch)
- **IaC**: Terraform, Terragrunt, OPA policy-as-code
- **Observability**: Prometheus, Grafana, OpenTelemetry
- **Chaos**: AWS Fault Injection Simulator, custom experiment framework
- **CI/CD**: GitHub Actions with resilience gates
- **Languages**: Python, Go, Bash

## Test Results

All 84 pytest tests pass across 4 test files covering DR automation, chaos engineering, SLO monitoring, and infrastructure reliability.

## Relevance to Seccl

Seccl is an Octopus-owned wealthtech platform managing real-money investment infrastructure for financial advisers and wealth managers. This POC demonstrates:

1. **Cloud Resilience**: Multi-region failover patterns achieving RTO <15min, RPO <5min
2. **Chaos Engineering**: Structured AWS FIS experiments to find failure modes before they affect customers
3. **SRE Practices**: SLO/SLA instrumentation with Prometheus burn-rate alerting
4. **Regulated Environments**: Compliance-aware IaC with OPA policy gates and audit logging

## Author

Ram Gopal Reddy Basireddy | [LinkedIn](https://www.linkedin.com/in/ram-ba-29b110261/) | [GitHub](https://github.com/ramagopalb)
