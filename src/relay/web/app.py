"""Server-rendered FastAPI trace inspector, disagreement queue, and export API."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from relay.contracts.common import utc_now_iso
from relay.contracts.verdict import (
    ReviewerAction,
    ReviewerDecision,
    VerdictRecord,
    VerdictStatus,
)
from relay.engine.runner import RelayRunner, ReplayReport
from relay.storage.evidence_store import EvidenceStore, StoredRun
from relay.web.diff import compute_state_diffs

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True, slots=True)
class RunSummaryView:
    stored: StoredRun
    primary_verdict: VerdictRecord | None
    all_verdicts: list[VerdictRecord]
    has_disagreement: bool
    decision_count: int


def _primary_verdict(verdicts: list[VerdictRecord]) -> VerdictRecord | None:
    if not verdicts:
        return None
    for v in reversed(verdicts):
        if "state" in v.grader_version or "evidence" in v.grader_version:
            return v
    return verdicts[-1]


def _has_disagreement(verdicts: list[VerdictRecord]) -> bool:
    if not verdicts:
        return False
    outcomes = {v.outcome for v in verdicts}
    return len(outcomes) > 1 or VerdictStatus.REVIEW in outcomes


def _resolve_new_verdict(action: ReviewerAction, previous: VerdictStatus) -> VerdictStatus:
    if action == ReviewerAction.ACCEPT:
        return previous
    if action == ReviewerAction.OVERRIDE_PASS:
        return VerdictStatus.PASS
    if action == ReviewerAction.OVERRIDE_FAIL:
        return VerdictStatus.FAIL
    return VerdictStatus.REVIEW


def create_app(
    *,
    store: EvidenceStore,
    runner: RelayRunner | None = None,
) -> FastAPI:
    """Create the server-rendered Relay inspector FastAPI application."""
    app = FastAPI(title="Relay Trace Inspector", version="0.1.0")
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

    def _summarize_runs(
        *,
        case_id: str | None = None,
        agent_id: str | None = None,
        grader_version: str | None = None,
        verdict_filter: str | None = None,
    ) -> list[RunSummaryView]:
        stored_runs = store.list_runs(
            case_id=case_id or None,
            agent_id=agent_id or None,
        )
        summaries: list[RunSummaryView] = []
        for stored in stored_runs:
            verdicts = store.get_verdicts(stored.manifest.run_id)
            if grader_version:
                if not any(v.grader_version == grader_version for v in verdicts):
                    continue
                selected = next(v for v in reversed(verdicts) if v.grader_version == grader_version)
            else:
                selected = _primary_verdict(verdicts)

            if verdict_filter:
                if selected is None or selected.outcome.value != verdict_filter:
                    continue

            decisions = store.get_reviewer_decisions(stored.manifest.run_id)
            summaries.append(
                RunSummaryView(
                    stored=stored,
                    primary_verdict=selected,
                    all_verdicts=verdicts,
                    has_disagreement=_has_disagreement(verdicts),
                    decision_count=len(decisions),
                )
            )
        return summaries

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def runs_page(
        request: Request,
        case_id: str = Query(default=""),
        agent_id: str = Query(default=""),
        grader_version: str = Query(default=""),
        verdict: str = Query(default=""),
    ) -> HTMLResponse:
        all_runs = store.list_runs()
        case_options = sorted({r.manifest.case_id for r in all_runs})
        agent_options = sorted({r.manifest.agent_id for r in all_runs})
        grader_options = sorted(
            {
                v.grader_version
                for r in all_runs
                for v in store.get_verdicts(r.manifest.run_id)
            }
        )
        summaries = _summarize_runs(
            case_id=case_id or None,
            agent_id=agent_id or None,
            grader_version=grader_version or None,
            verdict_filter=verdict or None,
        )
        disagreement_count = sum(1 for s in _summarize_runs() if s.has_disagreement)
        return templates.TemplateResponse(
            request=request,
            name="runs.html",
            context={
                "summaries": summaries,
                "case_options": case_options,
                "agent_options": agent_options,
                "grader_options": grader_options,
                "verdict_options": [v.value for v in VerdictStatus],
                "filters": {
                    "case_id": case_id,
                    "agent_id": agent_id,
                    "grader_version": grader_version,
                    "verdict": verdict,
                },
                "disagreement_count": disagreement_count,
            },
        )

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_detail_page(
        request: Request,
        run_id: str,
        step: int | None = Query(default=None),
        replay: int = Query(default=0),
    ) -> HTMLResponse:
        try:
            stored = store.get_run(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.") from exc

        events = store.get_events(run_id)
        verdicts = store.get_verdicts(run_id)
        rewards = store.get_rewards(run_id)
        decisions = store.get_reviewer_decisions(run_id)
        table_diffs = compute_state_diffs(stored.starting_state, stored.final_state)

        selected_step = step
        highlighted_keys: set[str] = set()
        if selected_step is not None:
            for ev in events:
                if ev.ordinal == selected_step:
                    highlighted_keys = {
                        f"{ref.table}:{ref.record_id}" for ref in ev.affected_record_refs
                    }
                    break

        replay_report: ReplayReport | None = None
        if replay == 1 and runner is not None:
            replay_report = runner.replay(run_id)

        primary = _primary_verdict(verdicts)
        return templates.TemplateResponse(
            request=request,
            name="run_detail.html",
            context={
                "stored": stored,
                "events": events,
                "verdicts": verdicts,
                "primary_verdict": primary,
                "rewards": rewards,
                "decisions": decisions,
                "table_diffs": table_diffs,
                "selected_step": selected_step,
                "highlighted_keys": highlighted_keys,
                "replay_report": replay_report,
                "can_replay": runner is not None,
                "reviewer_actions": [a.value for a in ReviewerAction],
            },
        )

    @app.get("/disagreements", response_class=HTMLResponse)
    def disagreements_page(request: Request) -> HTMLResponse:
        items: list[dict[str, Any]] = []
        for summary in _summarize_runs():
            if not summary.has_disagreement:
                continue
            run_id = summary.stored.manifest.run_id
            primary = summary.primary_verdict
            failing_checks = [
                c
                for v in summary.all_verdicts
                for c in v.checks
                if c.applicable and c.passed is False
            ]
            items.append(
                {
                    "summary": summary,
                    "primary_verdict": primary,
                    "failing_checks": failing_checks,
                    "decisions": store.get_reviewer_decisions(run_id),
                }
            )
        return templates.TemplateResponse(
            request=request,
            name="disagreements.html",
            context={
                "items": items,
                "reviewer_actions": [a.value for a in ReviewerAction],
            },
        )

    @app.post("/runs/{run_id}/decisions")
    def record_decision(
        run_id: str,
        reviewer_id: str = Form(...),
        action: str = Form(...),
        reason: str = Form(...),
        second_reviewer_id: str = Form(default=""),
        return_to: str = Form(default=""),
    ) -> RedirectResponse:
        try:
            store.get_run(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.") from exc

        verdicts = store.get_verdicts(run_id)
        primary = _primary_verdict(verdicts)
        previous_verdict = primary.outcome if primary is not None else VerdictStatus.REVIEW
        parsed_action = ReviewerAction(action)
        new_verdict = _resolve_new_verdict(parsed_action, previous_verdict)

        decision = ReviewerDecision(
            decision_id=f"DEC-{uuid.uuid4().hex[:10].upper()}",
            run_id=run_id,
            reviewer_id=reviewer_id.strip() or "reviewer",
            action=parsed_action,
            previous_verdict=previous_verdict,
            new_verdict=new_verdict,
            reason=reason.strip() or "No reason provided.",
            second_reviewer_id=second_reviewer_id.strip() or None,
            created_at_utc=utc_now_iso(),
        )
        store.save_reviewer_decision(decision)

        allowed_targets = {"/disagreements", f"/runs/{run_id}"}
        target = return_to if return_to in allowed_targets else f"/runs/{run_id}"
        return RedirectResponse(url=target, status_code=303)

    @app.get("/runs/{run_id}/export")
    def export_run_bundle(run_id: str) -> JSONResponse:
        try:
            stored = store.get_run(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.") from exc

        payload = {
            "manifest": stored.manifest.model_dump(mode="json"),
            "gateway_faults": stored.gateway_faults,
            "starting_state": stored.starting_state.model_dump(mode="json"),
            "final_state": (
                stored.final_state.model_dump(mode="json") if stored.final_state else None
            ),
            "final_snapshot_hash": stored.final_snapshot_hash,
            "events": [ev.model_dump(mode="json") for ev in store.get_events(run_id)],
            "verdicts": [v.model_dump(mode="json") for v in store.get_verdicts(run_id)],
            "rewards": [r.model_dump(mode="json") for r in store.get_rewards(run_id)],
            "reviewer_decisions": [
                d.model_dump(mode="json") for d in store.get_reviewer_decisions(run_id)
            ],
        }
        return JSONResponse(content=payload)

    @app.get("/export/comparison")
    def export_comparison_report() -> JSONResponse:
        rows = []
        for summary in _summarize_runs():
            run_id = summary.stored.manifest.run_id
            rows.append(
                {
                    "run_id": run_id,
                    "case_id": summary.stored.manifest.case_id,
                    "agent_id": summary.stored.manifest.agent_id,
                    "termination_reason": (
                        summary.stored.manifest.termination_reason.value
                        if summary.stored.manifest.termination_reason
                        else None
                    ),
                    "has_disagreement": summary.has_disagreement,
                    "verdicts": {
                        v.grader_version: {
                            "outcome": v.outcome.value,
                            "diagnostic_score": v.diagnostic_score,
                            "hard_failures": v.hard_failures,
                        }
                        for v in summary.all_verdicts
                    },
                    "rewards": {
                        f"{r.policy_name}:{r.policy_version}": r.reward_value
                        for r in store.get_rewards(run_id)
                    },
                    "reviewer_decisions": [
                        d.model_dump(mode="json") for d in store.get_reviewer_decisions(run_id)
                    ],
                }
            )
        return JSONResponse(
            content={
                "generated_at_utc": utc_now_iso(),
                "run_count": len(rows),
                "disagreement_count": sum(1 for r in rows if r["has_disagreement"]),
                "runs": rows,
            }
        )

    return app
