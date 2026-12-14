# support-triage-agent

Automated B2B Support Ticket Classification, SLA Priority Routing & HTTP Microservice (`python`).

## What Problem It Solves
Unstructured support tickets delay critical production outage responses and overwhelm tier-1 teams with duplicate alerts. This service validates incoming ticket webhooks, deduplicates repeat ticket IDs via SHA-256 `IdempotencyStore`, classifies tickets into engineering/security/billing queues with deterministic SLA fallback (never crashing if an LLM classifier times out), and exposes both a batch CLI and a lightweight HTTP endpoint (`POST /triage`).

## Architecture

```text
  [ Webhook / Email Ticket JSON ]
                 │
                 ▼
      [ src/resilience.py ]
  Schema Validation + Ticket Idempotency
                 │
                 ▼
       [ src/triage.py ]
  Optional LLM Classifier ──(timeout/error)──► Deterministic SLA Rules
                 │
                 ▼
  [ Queue Assignment + SLA Target + First Response Draft ]
```

## SLA & Queue Routing Matrix
| Category | Default Queue | Priority | SLA Target |
|---|---|---:|---:|
| `outage_incident` | `sre-oncall` | `P1` | 15 min |
| `security_access` | `security-ops` | `P2` | 60 min |
| `billing_dispute` | `finance-billing` | `P2` | 60 min |
| `integration_bug` | `api-support-tier2` | `P2` / `P3` | 60 / 240 min |
| `how_to_question` | `developer-success` | `P3` / `P4` | 240 / 1440 min |

## Project Structure
- `src/triage.py` — Ticket classifier (`classify_ticket`), SLA calculator, queue mapper, and deterministic fallback.
- `src/resilience.py` — Required-field validation, `IdempotencyStore`, and `Retry-After`-aware `429`/timeout retry executor.
- `src/app.py` — Pipeline runner (`run_pipeline`, `triage_batch`), stdlib HTTP server (`GET /health`, `POST /triage`), and CLI.
- `dummy_data/` — Synthetic `@example.com` fixtures (`sample_input.json`, `sample_tickets.json`).
- `tests/` — Smoke, SLA routing, LLM timeout fallback, live HTTP server, and CLI tests.
- `DELIVERY_CHECKLIST.md` — 8-point pre-delivery security & quality checklist.

## Setup & Usage

```powershell
# 1. Copy environment template
Copy-Item .env.example .env

# 2. Run all unit tests
py -m unittest discover -s tests -v

# 3. Run batch triage on synthetic dummy_data/sample_tickets.json
py -m src.app --input dummy_data/sample_tickets.json

# 4. Optional: start local HTTP microservice (GET /health, POST /triage)
py -m src.app --serve --port 8010
```

## Sample Output (`py -m src.app --input dummy_data/sample_tickets.json`)
```json
{
  "total_tickets": 5,
  "p1_escalations": 1,
  "duplicate_count": 1
}
```
- `TKT-9001` (Production API 500 outage) → `P1`, `sre-oncall`, `sla_minutes: 15`, `escalate_immediately: true`.
- `TKT-9002` (SSO SAML token rotation) → `P2`, `security-ops`.
- Duplicate `TKT-9001` (`ticket-9005`) → `status: "skipped_duplicate"`.

## Security & Privacy Notes
- Zero real customer tickets or API secrets; all fixtures use synthetic `@example.com` payloads.
- Security tickets instruct users never to paste raw credentials.
