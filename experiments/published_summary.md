# Relay Experiment Comparison Report

- **Report version:** `1.0.0`
- **Case IDs:** `O2C014`, `O2C014_DAMAGED`
- **Adjudicated denominators:** `known_successes=3`, `known_failures=2`

## 1. Grader Comparison

| Grader | True Pass | True Fail | False Pass | False Fail | Abstentions | Invalid | False Pass Rate | False Failure Rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `evidence-judge-v1` | 3 | 2 | 0 | 0 | 0 | 0 | 0.00% | 0.00% |
| `state-process-rubric-v1` | 3 | 2 | 0 | 0 | 0 | 0 | 0.00% | 0.00% |
| `transcript-judge-v1` | 3 | 0 | 2 | 0 | 0 | 0 | 100.00% | 0.00% |

## 2. Repeatability (Scripted Controls)

| Case ID | Attempts | Mean Success | All Succeeded |
| --- | ---: | ---: | --- |
| `O2C014` | 3 | 100.00% | yes |
| `O2C014_DAMAGED` | 3 | 100.00% | yes |

## 3. Reward Sensitivity

| Run ID | Business Verdict | Diagnostic | Binary | Weighted | Constrained |
| --- | --- | ---: | ---: | ---: | ---: |
| `exp_o2c014_damaged_valid` | `pass` | 1.00 | 1.00 | 0.95 | 0.95 |
| `exp_o2c014_false_success` | `fail` | 0.24 | 0.00 | 0.21 | -1.00 |
| `exp_o2c014_valid_direct` | `pass` | 1.00 | 1.00 | 0.95 | 0.95 |
| `exp_o2c014_valid_retry` | `pass` | 1.00 | 1.00 | 0.94 | 0.94 |
| `exp_o2c014_wrong_customer` | `fail` | 0.30 | 0.00 | 0.25 | -1.00 |
