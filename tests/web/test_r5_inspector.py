"""Acceptance tests for Package R5: FastAPI inspector, disagreements, and Playwright flow."""

from __future__ import annotations

import socket
import threading
import time
import uuid

import psycopg
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from relay.storage import InMemoryEvidenceStore, default_database_url
from relay.web import create_app, seed_example_demo_store, seed_postgres_demo


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class TestInspectorPrototypeOnExampleEvents:
    """Verify server-rendered HTML pages, filters, empty screen, replay, and exports."""

    def test_empty_screen_explains_how_to_generate_first_run(self) -> None:
        app = create_app(store=InMemoryEvidenceStore())
        client = TestClient(app)
        resp = client.get("/")
        assert resp.status_code == 200
        assert "No evaluation runs found" in resp.text
        assert "make demo" in resp.text

    def test_runs_filters_trace_replay_and_exports_on_example_demo(self) -> None:
        store, runner, run_ids = seed_example_demo_store()
        app = create_app(store=store, runner=runner)
        client = TestClient(app)

        # Runs page lists all 4 reference runs and surfaces disagreements
        resp = client.get("/")
        assert resp.status_code == 200
        for run_id in run_ids:
            assert run_id in resp.text
        assert "Open Disagreement Queue (2)" in resp.text

        # Filter by verdict=fail returns only false_success and wrong_customer
        filtered = client.get("/?verdict=fail")
        assert filtered.status_code == 200
        assert "demo_o2c014_false_success" in filtered.text
        assert "demo_o2c014_wrong_customer" in filtered.text
        assert "demo_o2c014_valid_direct" not in filtered.text

        # Inspect trace + replay verification on valid_direct
        detail = client.get("/runs/demo_o2c014_valid_direct?replay=1")
        assert detail.status_code == 200
        assert "Action Timeline" in detail.text
        assert "Database Record Comparison" in detail.text
        assert "Replay Verification" in detail.text
        assert "matched" in detail.text

        # Single-case bundle export and comparison report export
        bundle = client.get("/runs/demo_o2c014_wrong_customer/export")
        assert bundle.status_code == 200
        data = bundle.json()
        assert data["manifest"]["run_id"] == "demo_o2c014_wrong_customer"
        assert len(data["verdicts"]) == 2
        assert len(data["rewards"]) == 3

        comp = client.get("/export/comparison")
        assert comp.status_code == 200
        comp_data = comp.json()
        assert comp_data["run_count"] == 4
        assert comp_data["disagreement_count"] == 2


class TestInspectorPlaywrightBrowserFlow:
    """Exit check: a real browser opens a live disagreement and records a reviewer decision."""

    def test_browser_opens_real_disagreement_highlights_rows_and_records_decision(self) -> None:
        dsn = default_database_url()
        prefix = f"pw_{uuid.uuid4().hex[:8]}"
        store, runner, run_ids = seed_postgres_demo(dsn=dsn, run_prefix=prefix)
        app = create_app(store=store, runner=runner)

        port = _free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        # Wait until live Uvicorn server accepts connections
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 10.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started, "Inspector server failed to start in time"

        wrong_run_id = f"{prefix}_wrong_customer"
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()

                # 1. Open Runs page and verify disagreement link
                page.goto(base_url, wait_until="networkidle")
                assert page.locator("text=Evaluation Runs").is_visible()
                page.click("a[href='/disagreements']")
                page.wait_for_url(f"{base_url}/disagreements")

                # 2. Verify real disagreement on wrong_customer shows claim & row evidence
                card = page.locator(f"[data-disagreement-run='{wrong_run_id}']")
                assert card.is_visible()
                card_text = card.inner_text()
                assert "transcript-judge-v1" in card_text
                assert "state-process-rubric-v1" in card_text
                assert "hard.unrelated_customer_unchanged" in card_text

                # 3. Record a reviewer decision preserving old verdict and reason
                card.locator("input[name='reviewer_id']").fill("kelly")
                card.locator("select[name='action']").select_option("accept")
                card.locator("input[name='reason']").fill(
                    "Confirmed FAIL: refund row belongs to CUST-102 / ORD1083, not ORD1082."
                )
                card.locator("button[type='submit']").click()
                page.wait_for_load_state("networkidle")

                # Decision appears persisted in the rendered HTML
                updated_card = page.locator(f"[data-disagreement-run='{wrong_run_id}']")
                assert "Confirmed FAIL: refund row belongs to CUST-102 / ORD1083" in (
                    updated_card.inner_text()
                )

                # 4. Open full trace page, click issue_refund step, verify row highlight
                updated_card.locator("a", has_text="Open Full Trace").click()
                page.wait_for_url(f"{base_url}/runs/{wrong_run_id}")
                refund_step = page.locator(".step-item", has_text="issue_refund").first
                refund_step.click()
                highlighted = page.locator("tr.row-highlighted")
                assert highlighted.count() >= 1
                assert "ORD1083" in page.content()

                browser.close()

            # 5. Verify reviewer decision persisted in PostgreSQL relay_meta.reviewer_decisions
            decisions = store.get_reviewer_decisions(wrong_run_id)
            assert len(decisions) == 1
            assert decisions[0].reviewer_id == "kelly"
            assert decisions[0].previous_verdict.value == "fail"
            assert decisions[0].new_verdict.value == "fail"
            assert "CUST-102" in decisions[0].reason
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            with psycopg.connect(dsn) as conn:
                for run_id in run_ids:
                    conn.execute("DELETE FROM relay_meta.runs WHERE run_id = %s", (run_id,))
                conn.commit()
