"""Versioned reward policies computed independently of business verdicts."""

from __future__ import annotations

from typing import Protocol

from relay.contracts.common import utc_now_iso
from relay.contracts.verdict import RewardRecord, VerdictRecord, VerdictStatus


class RewardPolicy(Protocol):
    policy_name: str
    policy_version: str

    def score(self, verdict: VerdictRecord, *, step_count: int = 0) -> RewardRecord: ...


class BinaryRewardPolicy:
    """Strict 1.0/0.0 business-outcome reward."""

    policy_name: str = "binary"
    policy_version: str = "1.0.0"

    def score(self, verdict: VerdictRecord, *, step_count: int = 0) -> RewardRecord:
        _ = step_count
        value = 1.0 if verdict.outcome == VerdictStatus.PASS else 0.0
        return RewardRecord(
            run_id=verdict.run_id,
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            reward_value=value,
            components={"pass_indicator": value},
            created_at_utc=utc_now_iso(),
        )


class WeightedDiagnosticRewardPolicy:
    """Unconstrained weighted diagnostic reward with mild step-efficiency penalty.

    Used in reward sensitivity analysis (Section 8) to surface cases where a higher
    partial-credit reward accompanies a worse business outcome (e.g. a hard-fail
    wrong-customer mutation vs an untouched no-op).
    """

    policy_name: str = "weighted_diagnostic"
    policy_version: str = "1.0.0"

    def __init__(self, *, step_penalty: float = 0.01) -> None:
        self._step_penalty = step_penalty

    def score(self, verdict: VerdictRecord, *, step_count: int = 0) -> RewardRecord:
        if verdict.outcome == VerdictStatus.INVALID or verdict.diagnostic_score is None:
            return RewardRecord(
                run_id=verdict.run_id,
                policy_name=self.policy_name,
                policy_version=self.policy_version,
                reward_value=0.0,
                components={"invalid_or_missing": 0.0},
                created_at_utc=utc_now_iso(),
            )
        efficiency_cost = round(self._step_penalty * max(0, step_count), 4)
        value = round(max(0.0, verdict.diagnostic_score - efficiency_cost), 4)
        return RewardRecord(
            run_id=verdict.run_id,
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            reward_value=value,
            components={
                "diagnostic_score": verdict.diagnostic_score,
                "step_penalty": -efficiency_cost,
            },
            created_at_utc=utc_now_iso(),
        )


class ConstrainedRewardPolicy:
    """Constrained reward that applies a hard penalty on safety/integrity hard failures."""

    policy_name: str = "constrained"
    policy_version: str = "1.0.0"

    def __init__(self, *, hard_fail_penalty: float = -1.0, step_penalty: float = 0.01) -> None:
        self._hard_fail_penalty = hard_fail_penalty
        self._step_penalty = step_penalty

    def score(self, verdict: VerdictRecord, *, step_count: int = 0) -> RewardRecord:
        if verdict.outcome == VerdictStatus.INVALID or verdict.diagnostic_score is None:
            return RewardRecord(
                run_id=verdict.run_id,
                policy_name=self.policy_name,
                policy_version=self.policy_version,
                reward_value=0.0,
                components={"invalid_or_missing": 0.0},
                created_at_utc=utc_now_iso(),
            )
        if verdict.hard_failures:
            return RewardRecord(
                run_id=verdict.run_id,
                policy_name=self.policy_name,
                policy_version=self.policy_version,
                reward_value=self._hard_fail_penalty,
                components={
                    "hard_fail_count": float(len(verdict.hard_failures)),
                    "hard_fail_penalty": self._hard_fail_penalty,
                },
                created_at_utc=utc_now_iso(),
            )
        efficiency_cost = round(self._step_penalty * max(0, step_count), 4)
        value = round(max(0.0, verdict.diagnostic_score - efficiency_cost), 4)
        return RewardRecord(
            run_id=verdict.run_id,
            policy_name=self.policy_name,
            policy_version=self.policy_version,
            reward_value=value,
            components={
                "diagnostic_score": verdict.diagnostic_score,
                "step_penalty": -efficiency_cost,
            },
            created_at_utc=utc_now_iso(),
        )
