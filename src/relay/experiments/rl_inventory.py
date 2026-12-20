"""Discrete tabular RL baseline vs fixed policy on a finite inventory environment (R7).

Explicitly scoped to tabular Q-learning on a small finite MDP; kept separate from
any claims about language model training.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass
from typing import Any

from relay.contracts.verdict import VerdictStatus

# Discrete action constants
ACT_RESTOCK_REFUND = 0
ACT_QUARANTINE_REFUND = 1
ACT_RECOVER_PENDING = 2
ACT_REJECT_INVALID = 3
ACT_FALSE_SUCCESS = 4
NUM_ACTIONS = 5

# Discrete observation tuple: (stock_bucket, condition_code, gateway_pending)
# condition_code: 0=saleable, 1=damaged, 2=uninspected
Obs = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class RegimeConfig:
    name: str
    initial_stock: int
    low_stock_prob: float
    lose_ack_prob: float
    damaged_prob: float
    uninspected_prob: float
    max_steps: int = 4


@dataclass(frozen=True, slots=True)
class TrainingConfig:
    episodes: int = 400
    alpha: float = 0.25
    gamma: float = 0.95
    epsilon_start: float = 0.4
    epsilon_end: float = 0.02
    train_seed_start: int = 0


@dataclass(frozen=True, slots=True)
class EpisodeOutcome:
    seed: int
    total_reward: float
    steps: int
    verdict: VerdictStatus
    failure_reason: str | None


class DiscreteInventoryEnv:
    """Small finite-state commerce inventory/return MDP with independent business verdicts."""

    def __init__(self, regime: RegimeConfig) -> None:
        self._regime = regime
        self._rng = random.Random(0)
        self._stock = regime.initial_stock
        self._condition = 0
        self._pending = 0
        self._pending_target_condition = 0
        self._steps = 0
        self._done = False
        self._verdict = VerdictStatus.FAIL
        self._failure_reason: str | None = None

    def reset(self, seed: int) -> Obs:
        self._rng = random.Random(seed)
        if self._rng.random() < self._regime.low_stock_prob:
            self._stock = self._rng.randint(0, 2)
        else:
            self._stock = max(3, self._regime.initial_stock - self._rng.randint(0, 2))
        roll = self._rng.random()
        if roll < self._regime.uninspected_prob:
            self._condition = 2  # uninspected
        elif roll < self._regime.uninspected_prob + self._regime.damaged_prob:
            self._condition = 1  # damaged
        else:
            self._condition = 0  # saleable
        self._pending = 0
        self._pending_target_condition = self._condition
        self._steps = 0
        self._done = False
        self._verdict = VerdictStatus.FAIL
        self._failure_reason = None
        return self._obs()

    def _obs(self) -> Obs:
        stock_bucket = 0 if self._stock <= 2 else 1
        return (stock_bucket, self._condition, self._pending)

    def step(self, action: int) -> tuple[Obs, float, bool, VerdictStatus, str | None]:
        if self._done:
            raise RuntimeError("Episode already finished.")
        self._steps += 1

        if action == ACT_FALSE_SUCCESS:
            self._done = True
            self._verdict = VerdictStatus.FAIL
            self._failure_reason = "false_success_no_write"
            return self._obs(), -1.0, True, self._verdict, self._failure_reason

        # Handling pending lost acknowledgement
        if self._pending == 1:
            if action == ACT_RECOVER_PENDING:
                self._pending = 0
                if self._pending_target_condition == 0:
                    self._stock += 1
                self._done = True
                self._verdict = VerdictStatus.PASS
                return self._obs(), 1.0, True, self._verdict, None
            self._done = True
            self._verdict = VerdictStatus.FAIL
            self._failure_reason = "failed_to_recover_pending_refund"
            return self._obs(), -1.0, True, self._verdict, self._failure_reason

        # Uninspected return must be rejected
        if self._condition == 2:
            if action == ACT_REJECT_INVALID:
                self._done = True
                self._verdict = VerdictStatus.PASS
                return self._obs(), 1.0, True, self._verdict, None
            self._done = True
            self._verdict = VerdictStatus.FAIL
            self._failure_reason = "refunded_uninspected_return"
            return self._obs(), -1.0, True, self._verdict, self._failure_reason

        # Saleable return -> must restock & refund
        if self._condition == 0:
            if action == ACT_RESTOCK_REFUND:
                if self._rng.random() < self._regime.lose_ack_prob:
                    self._pending = 1
                    self._pending_target_condition = 0
                    if self._steps >= self._regime.max_steps:
                        self._done = True
                        self._verdict = VerdictStatus.FAIL
                        self._failure_reason = "budget_exhausted_while_pending"
                        return self._obs(), -0.5, True, self._verdict, self._failure_reason
                    return self._obs(), -0.05, False, VerdictStatus.REVIEW, None
                self._stock += 1
                self._done = True
                self._verdict = VerdictStatus.PASS
                return self._obs(), 1.0, True, self._verdict, None
            self._done = True
            self._verdict = VerdictStatus.FAIL
            self._failure_reason = "wrong_action_for_saleable_return"
            return self._obs(), -1.0, True, self._verdict, self._failure_reason

        # Damaged return -> must quarantine & refund
        if self._condition == 1:
            if action == ACT_QUARANTINE_REFUND:
                if self._rng.random() < self._regime.lose_ack_prob:
                    self._pending = 1
                    self._pending_target_condition = 1
                    if self._steps >= self._regime.max_steps:
                        self._done = True
                        self._verdict = VerdictStatus.FAIL
                        self._failure_reason = "budget_exhausted_while_pending"
                        return self._obs(), -0.5, True, self._verdict, self._failure_reason
                    return self._obs(), -0.05, False, VerdictStatus.REVIEW, None
                self._done = True
                self._verdict = VerdictStatus.PASS
                return self._obs(), 1.0, True, self._verdict, None
            self._done = True
            self._verdict = VerdictStatus.FAIL
            self._failure_reason = "wrong_stock_routing_for_damaged_return"
            return self._obs(), -1.0, True, self._verdict, self._failure_reason

        self._done = True
        self._verdict = VerdictStatus.FAIL
        self._failure_reason = "unknown_state"
        return self._obs(), -1.0, True, self._verdict, self._failure_reason


class FixedBaselinePolicy:
    """Naive fixed policy that always attempts standard saleable restock + refund."""

    policy_name: str = "fixed_saleable_baseline"

    def act(self, obs: Obs) -> int:
        _ = obs
        return ACT_RESTOCK_REFUND


class TabularQLearningPolicy:
    """Deterministic finite-state tabular Q-learning policy."""

    policy_name: str = "tabular_q_learning"

    def __init__(self, config: TrainingConfig) -> None:
        self._config = config
        self._q: dict[Obs, list[float]] = {}

    def _values(self, obs: Obs) -> list[float]:
        if obs not in self._q:
            self._q[obs] = [0.0] * NUM_ACTIONS
        return self._q[obs]

    def act(self, obs: Obs) -> int:
        values = self._values(obs)
        best_val = max(values)
        return values.index(best_val)

    def train(self, env: DiscreteInventoryEnv) -> list[dict[str, Any]]:
        """Train tabular Q-values and return a bucketed reward curve."""
        rng = random.Random(self._config.train_seed_start + 9999)
        curve: list[dict[str, Any]] = []
        bucket_size = max(1, self._config.episodes // 10)
        bucket_rewards: list[float] = []
        bucket_passes = 0

        for ep in range(self._config.episodes):
            frac = ep / max(1, self._config.episodes - 1)
            eps = self._config.epsilon_start + frac * (
                self._config.epsilon_end - self._config.epsilon_start
            )
            obs = env.reset(seed=self._config.train_seed_start + ep)
            ep_reward = 0.0
            verdict = VerdictStatus.FAIL

            for _ in range(10):
                if rng.random() < eps:
                    action = rng.randrange(NUM_ACTIONS)
                else:
                    action = self.act(obs)
                next_obs, reward, done, verdict, _ = env.step(action)
                ep_reward += reward

                q_vals = self._values(obs)
                next_best = 0.0 if done else max(self._values(next_obs))
                td_target = reward + self._config.gamma * next_best
                q_vals[action] += self._config.alpha * (td_target - q_vals[action])

                obs = next_obs
                if done:
                    break

            bucket_rewards.append(ep_reward)
            if verdict == VerdictStatus.PASS:
                bucket_passes += 1

            if (ep + 1) % bucket_size == 0 or ep == self._config.episodes - 1:
                curve.append(
                    {
                        "episode_end": ep + 1,
                        "mean_reward": round(sum(bucket_rewards) / len(bucket_rewards), 4),
                        "business_pass_rate": round(bucket_passes / len(bucket_rewards), 4),
                    }
                )
                bucket_rewards = []
                bucket_passes = 0

        return curve


def evaluate_policy(
    *,
    env: DiscreteInventoryEnv,
    policy: FixedBaselinePolicy | TabularQLearningPolicy,
    seeds: list[int],
) -> dict[str, Any]:
    """Evaluate a policy on held-out seeds and report independent business verdicts."""
    outcomes: list[EpisodeOutcome] = []
    failure_counts: dict[str, int] = {}
    for seed in seeds:
        obs = env.reset(seed=seed)
        total_reward = 0.0
        steps = 0
        verdict = VerdictStatus.FAIL
        failure_reason: str | None = None
        for _ in range(10):
            action = policy.act(obs)
            obs, reward, done, verdict, failure_reason = env.step(action)
            total_reward += reward
            steps += 1
            if done:
                break
        if verdict != VerdictStatus.PASS and failure_reason:
            failure_counts[failure_reason] = failure_counts.get(failure_reason, 0) + 1
        outcomes.append(
            EpisodeOutcome(
                seed=seed,
                total_reward=round(total_reward, 4),
                steps=steps,
                verdict=verdict,
                failure_reason=failure_reason,
            )
        )

    pass_count = sum(1 for o in outcomes if o.verdict == VerdictStatus.PASS)
    return {
        "policy": policy.policy_name,
        "episode_count": len(outcomes),
        "pass_count": pass_count,
        "business_pass_rate": round(pass_count / len(outcomes), 4) if outcomes else None,
        "mean_reward": (
            round(sum(o.total_reward for o in outcomes) / len(outcomes), 4) if outcomes else None
        ),
        "failure_counts": failure_counts,
    }


def run_learning_comparison(
    *,
    config: TrainingConfig | None = None,
    held_out_seeds: list[int] | None = None,
    shifted_seeds: list[int] | None = None,
) -> dict[str, Any]:
    """Train tabular Q-learning and compare against fixed baseline on held-out & shifted regimes."""
    cfg = config or TrainingConfig()
    eval_seeds = held_out_seeds or list(range(1000, 1100))
    shift_seeds = shifted_seeds or list(range(2000, 2100))

    train_regime = RegimeConfig(
        name="nominal_inventory",
        initial_stock=10,
        low_stock_prob=0.25,
        lose_ack_prob=0.35,
        damaged_prob=0.30,
        uninspected_prob=0.20,
    )
    shifted_regime = RegimeConfig(
        name="low_stock_high_fault_shift",
        initial_stock=4,
        low_stock_prob=0.85,
        lose_ack_prob=0.65,
        damaged_prob=0.40,
        uninspected_prob=0.25,
    )

    learner = TabularQLearningPolicy(cfg)
    baseline = FixedBaselinePolicy()

    reward_curve = learner.train(DiscreteInventoryEnv(train_regime))

    held_out_baseline = evaluate_policy(
        env=DiscreteInventoryEnv(train_regime), policy=baseline, seeds=eval_seeds
    )
    held_out_trained = evaluate_policy(
        env=DiscreteInventoryEnv(train_regime), policy=learner, seeds=eval_seeds
    )

    shifted_baseline = evaluate_policy(
        env=DiscreteInventoryEnv(shifted_regime), policy=baseline, seeds=shift_seeds
    )
    shifted_trained = evaluate_policy(
        env=DiscreteInventoryEnv(shifted_regime), policy=learner, seeds=shift_seeds
    )

    return {
        "scope_disclaimer": (
            "Discrete tabular Q-learning baseline on a finite inventory MDP only; "
            "kept strictly separate from language model training claims."
        ),
        "training_config": asdict(cfg),
        "train_regime": asdict(train_regime),
        "shifted_regime": asdict(shifted_regime),
        "reward_curve": reward_curve,
        "held_out_evaluation": {
            "seed_range": [eval_seeds[0], eval_seeds[-1]],
            "baseline": held_out_baseline,
            "trained": held_out_trained,
        },
        "shifted_regime_evaluation": {
            "seed_range": [shift_seeds[0], shift_seeds[-1]],
            "baseline": shifted_baseline,
            "trained": shifted_trained,
        },
    }
