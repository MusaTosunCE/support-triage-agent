# support-triage-agent

Automated B2B Support Ticket Classification, Priority Scoring & Routing Service (`fastapi`).

## Portfolio Highlights
- **Problem Solved:** Classifies inbound support tickets by urgency and category, routing high-priority incidents to the right queue.
- **Reliability & Error Handling:** Strict payload validation (`src/resilience.py`), HTTP `429` exponential backoff retries, timeout protection, and synthetic test isolation.
- **Privacy Guarantee:** Zero real customer tickets or live API keys; all payloads use RFC 2606 `@example.com` dummy data.

## Project Structure
- `src/app.py`: Support triage pipeline entrypoint (`run_pipeline`).
- `src/resilience.py`: Input validation, `429` retry/backoff, and timeout guards.
- `dummy_data/sample_input.json`: Synthetic support ticket payload.
- `tests/test_project_smoke.py`: Automated smoke, validation, retry, and timeout tests.
- `DELIVERY_CHECKLIST.md`: 8-point pre-delivery security & quality checklist.

## Quickstart & Verification
```powershell
Copy-Item .env.example .env
py -m unittest discover -s tests -v
```
