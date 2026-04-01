# Event Planner API Contract (Stage 1)

This document captures the Stage 1 API contract additions for the EventPlanV2 pipeline.
It is focused on session-authenticated `/api/*` endpoints used by the web app.

## Authentication and CSRF

1. Session cookie auth is required for protected endpoints.
2. State-changing requests require `X-CSRF-Token` (strict mode enabled by default).
3. CSRF failure response shape:

```json
{
  "success": false,
  "error": "Invalid CSRF token",
  "code": "csrf_invalid"
}
```

## `POST /api/plan-event`

Initiates staged event planning.

### Request (existing + new optional fields)

```json
{
  "event_topic": "Leadership Offsite",
  "event_description": "Annual leadership alignment retreat",
  "event_city": "Austin, TX",
  "tentative_date": "2026-06-10",
  "expected_participants": 120,
  "budget": 85000,
  "venue_type": "Conference Hall",
  "planning_preferences": {
    "risk_tolerance": "medium",
    "quality_mode": "high",
    "style": "detailed"
  },
  "constraints": {
    "accessibility": "Wheelchair accessible venue and ADA-compliant restrooms",
    "must_include": ["on-site AV support"],
    "must_exclude": ["outdoor-only venue"]
  }
}
```

### Response (202)

```json
{
  "success": true,
  "task_id": "uuid",
  "message": "Event planning initiated"
}
```

## `GET /api/status/<task_id>`

Returns staged execution progress.

### Response shape (running/completed/needs_revision)

```json
{
  "success": true,
  "task_id": "uuid",
  "status": "running",
  "stage": "stage_e_quality_gate",
  "quality_gates": {
    "budget_integrity": { "passed": true, "message": "..." },
    "evidence_integrity": { "passed": false, "message": "..." },
    "source_freshness_integrity": { "passed": true, "message": "..." },
    "citation_source_integrity": { "passed": true, "message": "..." }
  },
  "quality_score": 82.5,
  "revision_count": 1,
  "realtime_intelligence": {},
  "message": "Running quality gates"
}
```

`realtime_intelligence.sources` may include authoritative travel and calendar providers (for example Google Distance Matrix, Amadeus, Google Calendar, Microsoft Graph) when configured. The payload also includes `freshness` (TTL evaluation) and `snapshot_integrity` (SHA-256 hashes for source snapshots).

Terminal `status` values include:
1. `completed`
2. `needs_revision`
3. `failed`

For `completed` and `needs_revision`, `result`, `venue_data`, and `plan_json` are returned.

## `GET /api/event/<task_id>`

Returns historical plan with structured Stage 1 data.

### Response additions

```json
{
  "success": true,
  "task_id": "uuid",
  "result": "<html>",
  "venue_data": {},
  "realtime_intelligence": {},
  "plan_json": {},
  "citations": [],
  "assumptions": [],
  "risk_register": [],
  "quality_gates": {},
  "quality_score": 90.0,
  "revision_count": 0
}
```

## `POST /api/follow-up/<task_id>`

Generates grounded follow-up answers from stored plan context.

### Request additions

```json
{
  "question": "Rebalance this plan to reduce cost by 10%",
  "mode": "re-optimize-budget"
}
```

Allowed `mode` values:
1. `explain`
2. `re-optimize-budget`
3. `risk-review`

### Response additions

```json
{
  "success": true,
  "answer_markdown": "...",
  "answer_html": "...",
  "variants": [],
  "status": "completed",
  "mode": "re-optimize-budget",
  "grounding_score": 78.0,
  "message": "Follow-up answer completed."
}
```

## SSE: `GET /api/stream/<task_id>`

Additional terminal event:

```json
{
  "type": "needs_revision",
  "task_id": "uuid",
  "quality_gates": {},
  "quality_score": 72.0
}
```

## Security Notes

1. All examples are sanitized; do not store credentials in payloads.
2. Use HTTPS in production and set `SESSION_COOKIE_SECURE=true`.
3. Validate and sanitize user input before persistence or model invocation.
4. Maintain tenant/user scoping checks for all task/event reads.
