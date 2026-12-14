"""Domain tests for support-triage-agent: SLA routing, fallback, HTTP server, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request

from src.app import create_triage_server, run_pipeline, triage_batch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_TICKETS_PATH = PROJECT_ROOT / "dummy_data" / "sample_tickets.json"
SAMPLE_INPUT_PATH = PROJECT_ROOT / "dummy_data" / "sample_input.json"


class TestSupportTriage(unittest.TestCase):
    def test_batch_triage_priorities_queues_and_dedup(self) -> None:
        tickets = json.loads(SAMPLE_TICKETS_PATH.read_text(encoding="utf-8"))
        report = triage_batch(tickets)

        self.assertEqual(report["total_tickets"], 5)
        self.assertEqual(report["p1_escalations"], 1)
        self.assertEqual(report["duplicate_count"], 1)

        by_id = {r["record_id"]: r for r in report["results"]}
        self.assertEqual(by_id["ticket-9001"]["triage"]["priority"], "P1")
        self.assertEqual(by_id["ticket-9001"]["triage"]["assigned_queue"], "sre-oncall")
        self.assertEqual(by_id["ticket-9001"]["triage"]["sla_minutes"], 15)

        self.assertEqual(by_id["ticket-9002"]["triage"]["assigned_queue"], "security-ops")
        self.assertEqual(by_id["ticket-9003"]["triage"]["assigned_queue"], "finance-billing")
        self.assertEqual(by_id["ticket-9004"]["triage"]["assigned_queue"], "developer-success")
        self.assertEqual(report["results"][4]["status"], "skipped_duplicate")

    def test_llm_timeout_falls_back_to_deterministic_rules(self) -> None:
        ticket = json.loads(SAMPLE_INPUT_PATH.read_text(encoding="utf-8"))

        def failing_llm(_ticket: dict) -> dict:
            raise TimeoutError("LLM classification timed out")

        result = run_pipeline(ticket, llm_classifier=failing_llm)
        self.assertEqual(result["status"], "processed")
        self.assertEqual(result["triage"]["decision_source"], "deterministic_rules")
        self.assertEqual(result["triage"]["category"], "integration_bug")

    def test_live_http_server_health_triage_and_validation(self) -> None:
        server = create_triage_server(host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode("utf-8")), {"status": "ok"})

            ticket = json.loads(SAMPLE_INPUT_PATH.read_text(encoding="utf-8"))
            req = urllib.request.Request(
                url=f"http://127.0.0.1:{port}/triage",
                data=json.dumps(ticket).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["triage"]["assigned_queue"], "api-support-tier2")

            bad_req = urllib.request.Request(
                url=f"http://127.0.0.1:{port}/triage",
                data=json.dumps({"record_id": ""}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_cli_runs_on_sample_tickets(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "src.app", "--input", str(SAMPLE_TICKETS_PATH)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["total_tickets"], 5)
        self.assertEqual(data["p1_escalations"], 1)
        self.assertEqual(data["duplicate_count"], 1)


if __name__ == "__main__":
    unittest.main()
