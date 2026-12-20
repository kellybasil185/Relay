"""Acceptance tests for Package R7: Tabular RL learning baseline vs fixed policy."""

from __future__ import annotations

from relay.experiments import TrainingConfig, run_learning_comparison


class TestR7TabularLearningExtension:
    """Exit check: compare a trained policy with a baseline using a held-out case set."""

    def test_trained_tabular_policy_beats_baseline_on_held_out_and_shifted_regimes(self) -> None:
        result = run_learning_comparison(
            config=TrainingConfig(episodes=500, train_seed_start=0),
            held_out_seeds=list(range(1000, 1100)),
            shifted_seeds=list(range(2000, 2100)),
        )

        # Preserves training config, reward curve, and explicit scope disclaimer
        assert result["training_config"]["episodes"] == 500
        assert len(result["reward_curve"]) >= 5
        assert "language model" in result["scope_disclaimer"].lower()

        # Held-out unseen seeds: trained policy strongly beats fixed baseline on business verdicts
        held_base = result["held_out_evaluation"]["baseline"]
        held_trained = result["held_out_evaluation"]["trained"]
        assert held_trained["business_pass_rate"] > held_base["business_pass_rate"]
        assert held_trained["business_pass_rate"] >= 0.95
        assert held_base["business_pass_rate"] < 0.70

        # Shifted stock levels and higher fault rate: improvement persists!
        shift_base = result["shifted_regime_evaluation"]["baseline"]
        shift_trained = result["shifted_regime_evaluation"]["trained"]
        assert shift_trained["business_pass_rate"] > shift_base["business_pass_rate"]
        assert shift_trained["business_pass_rate"] >= 0.95
        assert shift_base["business_pass_rate"] < 0.50
