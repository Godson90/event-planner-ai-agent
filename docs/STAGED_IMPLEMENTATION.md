# Staged Implementation Plan and Status

This document tracks production hardening and feature delivery in explicit stages.
Security controls are mandatory acceptance criteria for every stage.

## Stage 1 — EventPlanV2 Contract + Quality-Gated Pipeline (Completed)

### Scope delivered
1. Canonical structured output contract (`EventPlanV2`) implemented in `src/core/event_plan_v2.py`.
2. Staged planning pipeline in `app.py` with explicit stage telemetry:
   - `stage_a_requirements`
   - `stage_b_market_sourcing`
   - `stage_c_feasibility_budget`
   - `stage_d_risk_operations`
   - `stage_e_quality_gate`
   - `stage_f_final_compose`
3. Quality gates enforced before successful completion:
   - budget integrity
   - evidence integrity
   - constraint integrity
   - completeness integrity
4. Selective retry path with `revision_count` and terminal `needs_revision` status when gates still fail.
5. Follow-up modes implemented with grounded response scoring:
   - `explain`
   - `re-optimize-budget`
   - `risk-review`
6. Frontend updated to send `planning_preferences` and `constraints` and handle `needs_revision`.
7. Regression tests added for new API contract behavior.

### Security controls in Stage 1
1. CSRF protection preserved for all state-changing session endpoints.
2. Tenant and user scoping preserved for status/event/follow-up reads.
3. No secret material logged in new pipeline logic.
4. Follow-up mode allowlist validation rejects unknown modes.
5. `needs_revision` prevents false-positive "successful" completion when quality gates fail.

### Database migration
- Revision: `f3c4d5e6a7b8`
- Adds to `events`:
  - `plan_json` (JSON)
  - `quality_gates` (JSON)
  - `quality_score` (float)
  - `revision_count` (int, default 0)
  - `last_stage` (string)

### Verification checklist
1. `python3 -m flask db upgrade`
2. `pytest -q tests/test_event_plan_v2_api_contract.py tests/test_security_auth.py tests/test_security_csrf.py tests/test_security_rate_limits.py tests/test_security_tenant_isolation.py tests/test_unit_core.py`
3. Validate `/api/plan-event` works with and without optional fields.
4. Validate `/api/status/<task_id>` includes stage and quality metadata.
5. Validate `/api/follow-up/<task_id>` rejects invalid mode and returns `grounding_score`.

---

## Stage 2 — Source Trust and Freshness Enforcement (In Progress)

### Objectives
1. Require source freshness thresholds for vendor and pricing claims.
2. Add per-claim provenance links between plan assertions and citations.
3. Block final completion when confidence is below policy threshold.

### Delivered so far
1. Added real-time intelligence aggregator: `src/tools/realtime_intelligence.py`.
2. Integrated authoritative-first source collection (Google Places, Yelp, NOAA/NWS, Ticketmaster) with optional MCP enrichment.
3. Expanded authoritative real-time coverage with travel and calendar sources:
   - Google Distance Matrix (travel-time risk signal)
   - Google Calendar (public calendar congestion signal)
   - Microsoft Graph calendar view (organization schedule signal)
   - Amadeus flight offers (travel availability and price pressure signal)
4. Added cross-source critical field scoring for:
   - price
   - availability
   - schedule
5. Added new quality gate: `source_crosscheck_integrity`.
6. Included real-time intelligence payloads in planning task state and API responses.
7. Added unit tests for source-crosscheck confirmation logic.
8. Added sanitized error reporting in source collectors to avoid leaking secret-bearing request details.
9. Added freshness TTL enforcement gate (`source_freshness_integrity`) based on per-source timestamps.
10. Added citation domain allowlist gate (`citation_source_integrity`) to block untrusted provenance links.
11. Added tamper-evident source snapshot hashing (`sha256`) for source payload auditability.

### Security priorities
1. Reject untrusted sources by domain allowlist for critical pricing claims.
2. Persist source retrieval timestamps for audit and review.
3. Add tamper-evident hashing for source payload snapshots.

---

## Stage 3 — Human Approval and Collaboration Workflow (Planned)

### Objectives
1. Add planner approval gates before final plan publication.
2. Add structured comments and revision audit trail.
3. Add role-based permissions for reviewer vs editor vs publisher.

### Security priorities
1. Enforce RBAC checks on all mutable review endpoints.
2. Immutable audit logging for approvals/rejections.
3. Cross-tenant access tests for review artifacts.
