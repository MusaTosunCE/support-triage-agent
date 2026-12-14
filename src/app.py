"""Support Triage Agent: validation, SLA routing, idempotency, CLI, and HTTP server."""

from __future__ import annotations

import argparse
import http.server
import json
import os
from pathlib import Path
from typing import Any, Callable, Sequence

from .resilience import IdempotencyStore, execute_with_retry, validate_payload
from .triage import classify_ticket


def _default_router(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "processed",
        "record_id": envelope["record_id"],
        "ticket_id": envelope["ticket_id"],
        "idempotency_key": envelope["idempotency_key"],
        "triage": envelope["triage"],
    }


def run_pipeline(
    payload: dict[str, Any],
    *,
    idempotency_store: IdempotencyStore | None = None,
    llm_classifier: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    worker: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate, triage, and idempotently route a support ticket payload."""
    validated = validate_payload(payload)
    ticket_id = str(validated.get("ticket_id") or validated["record_id"]).strip()

    idem_key = IdempotencyStore.build_key(ticket_id)
    if idempotency_store is not None and idempotency_store.has(idem_key):
        prior = idempotency_store.get(idem_key) or {}
        return {
            **prior,
            "status": "skipped_duplicate",
            "idempotency_key": idem_key,
        }

    max_retries = int(os.getenv("MAX_RETRIES", "3"))
    backoff = float(os.getenv("RETRY_BACKOFF_SECONDS", "0.05"))
    timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "15"))

    triage = classify_ticket(validated, llm_classifier=llm_classifier)
    envelope = {
        "record_id": validated["record_id"],
        "ticket_id": ticket_id,
        "idempotency_key": idem_key,
        "triage": triage,
    }
    fn = worker if worker is not None else _default_router
    result = execute_with_retry(
        lambda: fn(envelope),
        max_retries=max_retries,
        backoff_seconds=backoff,
        timeout_seconds=timeout,
    )

    if idempotency_store is not None:
        idempotency_store.record(idem_key, result)
    return result


def triage_batch(
    tickets: list[dict[str, Any]],
    *,
    idempotency_store: IdempotencyStore | None = None,
    llm_classifier: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Triage a batch of support tickets with deduplication and SLA counters."""
    store = idempotency_store if idempotency_store is not None else IdempotencyStore()
    results = [
        run_pipeline(ticket, idempotency_store=store, llm_classifier=llm_classifier)
        for ticket in tickets
    ]
    return {
        "total_tickets": len(results),
        "p1_escalations": sum(
            1
            for r in results
            if r["status"] == "processed" and r["triage"]["escalate_immediately"]
        ),
        "duplicate_count": sum(1 for r in results if r["status"] == "skipped_duplicate"),
        "results": results,
    }


class _TriageRequestHandler(http.server.BaseHTTPRequestHandler):
    """Minimal HTTP handler exposing GET /health and POST /triage."""

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/triage":
            self._send_json(404, {"error": "Not found"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw.strip() else {}
            result = run_pipeline(payload)
        except (json.JSONDecodeError, ValueError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, result)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def create_triage_server(
    host: str = "127.0.0.1",
    port: int = 8010,
) -> http.server.ThreadingHTTPServer:
    """Create a local stdlib HTTP server for real-time ticket triage."""
    return http.server.ThreadingHTTPServer((host, port), _TriageRequestHandler)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify, prioritize, and route B2B support tickets."
    )
    parser.add_argument("--input", help="Path to a JSON file (single ticket or list of tickets).")
    parser.add_argument("--serve", action="store_true", help="Start the local HTTP triage server.")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host.")
    parser.add_argument("--port", type=int, default=8010, help="HTTP bind port.")
    args = parser.parse_args(argv)

    if args.serve:
        server = create_triage_server(host=args.host, port=args.port)
        print(f"Support Triage Agent listening on http://{args.host}:{args.port}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.server_close()
        return 0

    default_path = Path(
        args.input or str(Path(__file__).resolve().parent.parent / "dummy_data" / "sample_tickets.json")
    )
    loaded = json.loads(default_path.read_text(encoding="utf-8"))
    if isinstance(loaded, list):
        output: dict[str, Any] = triage_batch(loaded)
    else:
        output = run_pipeline(loaded)

    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
