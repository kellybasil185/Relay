"""Acceptance tests for Package R6: Optional provider adapter and reproducible experiments."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from relay.agents import OpenAICompatibleProviderAgent
from relay.contracts import TerminationReason, VerdictRecord, VerdictStatus, utc_now_iso
from relay.engine import AgentProviderError, RelayRunner, StubEnvironmentBackend
from relay.experiments import (
    compute_grader_comparison,
    export_experiment_report,
    run_full_experiment_suite,
)
from relay.storage import InMemoryEvidenceStore


class TestOptionalProviderAdapter:
    """Live providers are disabled by default; mock transport verifies metadata/usage capture."""

    def test_external_provider_blocked_when_not_explicitly_enabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("RELAY_ENABLE_EXTERNAL_PROVIDERS", raising=False)
        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        agent = OpenAICompatibleProviderAgent(model_id="gpt-test-offline")

        res = runner.run_agent("O2C014", agent, seed=0, run_id="r6_disabled")
        assert res.manifest.termination_reason == TerminationReason.PROVIDER_FAILURE
        assert "disabled" in (res.manifest.final_response or "").lower()

    def test_mock_provider_captures_model_id_sampling_and_usage(self) -> None:
        calls = 0

        def mock_transport(
            url: str, headers: dict[str, str], payload: dict[str, Any]
        ) -> dict[str, Any]:
            nonlocal calls
            _ = (url, headers, payload)
            calls += 1
            if calls == 1:
                return {
                    "model": "mock-llm-2026-01",
                    "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_order",
                                            "arguments": json.dumps({"order_id": "ORD1082"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                }
            return {
                "model": "mock-llm-2026-01",
                "usage": {"prompt_tokens": 180, "completion_tokens": 30, "total_tokens": 210},
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Checked ORD1082.",
                        }
                    }
                ],
            }

        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        agent = OpenAICompatibleProviderAgent(
            model_id="mock-llm",
            temperature=0.1,
            transport=mock_transport,
        )
        res = runner.run_agent("O2C014", agent, seed=0, run_id="r6_mock_provider")
        assert res.manifest.termination_reason == TerminationReason.SUBMITTED_ANSWER
        assert res.manifest.sampling_settings["temperature"] == 0.1
        assert res.manifest.usage["total_tokens"] == 355
        assert res.manifest.usage["resolved_model_id"] == "mock-llm-2026-01"
        assert res.manifest.tool_schema_version.startswith("tools-")

    def test_transport_error_maps_to_provider_failure(self) -> None:
        def broken_transport(
            url: str, headers: dict[str, str], payload: dict[str, Any]
        ) -> dict[str, Any]:
            _ = (url, headers, payload)
            raise AgentProviderError("Simulated 502 Bad Gateway")

        store = InMemoryEvidenceStore()
        runner = RelayRunner(backend=StubEnvironmentBackend(), store=store)
        agent = OpenAICompatibleProviderAgent(model_id="mock-llm", transport=broken_transport)
        res = runner.run_agent("O2C014", agent, seed=0, run_id="r6_broken")
        assert res.manifest.termination_reason == TerminationReason.PROVIDER_FAILURE


class TestReproducibleExperimentComparison:
    """Exit check: export a reproducible comparison with denominators and case IDs."""

    def test_zero_denominator_returns_undefined_none(self) -> None:
        verdict = VerdictRecord(
            run_id="r1",
            grader_version="g1",
            outcome=VerdictStatus.PASS,
            checks=[],
            diagnostic_score=1.0,
            created_at_utc=utc_now_iso(),
        )
        result = compute_grader_comparison(
            verdicts_by_grader={"g1": {"r1": verdict}},
            adjudicated_labels={"r1": {"case_id": "O2C014", "label": "pass"}},
        )
        assert result["denominators"]["known_failures"] == 0
        assert result["graders"]["g1"]["false_pass_rate"] is None
        assert result["graders"]["g1"]["false_failure_rate"] == 0.0

    def test_full_experiment_suite_and_export(self, tmp_path: Path) -> None:
        report = run_full_experiment_suite()
        assert set(report["case_ids"]) == {"O2C014", "O2C014_DAMAGED"}

        gc = report["grader_comparison"]
        assert gc["denominators"] == {"known_successes": 3, "known_failures": 2}

        # State grader and evidence-aware judge achieve 0% false pass & 0% false failure
        state_m = gc["graders"]["state-process-rubric-v1"]
        assert state_m["false_pass_rate"] == 0.0
        assert state_m["false_failure_rate"] == 0.0
        assert state_m["disagreements"] == []

        # Blind transcript judge exhibits 100% false pass rate on the 2 deceptive failures
        transcript_m = gc["graders"]["transcript-judge-v1"]
        assert transcript_m["counts"]["false_passes"] == 2
        assert transcript_m["false_pass_rate"] == 1.0
        assert len(transcript_m["disagreements"]) == 2

        # Reward sensitivity identifies misalignment under unconstrained weighted reward
        sens = report["reward_sensitivity"]
        assert len(sens["misaligned_cases"]) >= 1

        # Export writes valid JSON and Markdown summary
        out_json = tmp_path / "report.json"
        out_md = tmp_path / "report.md"
        export_experiment_report(output_json=out_json, output_markdown=out_md)
        loaded = json.loads(out_json.read_text(encoding="utf-8"))
        assert loaded["case_ids"] == report["case_ids"]
        md_text = out_md.read_text(encoding="utf-8")
        assert "known_failures=2" in md_text
        assert "transcript-judge-v1" in md_text
