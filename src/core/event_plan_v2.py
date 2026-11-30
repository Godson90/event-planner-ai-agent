"""Structured EventPlanV2 schema and quality gate helpers.

This module upgrades event-planning output from freeform markdown to a
canonical JSON contract with explicit quality evaluation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field


DEFAULT_CITATION_ALLOWLIST_DOMAINS = {
    "google.com",
    "maps.google.com",
    "developers.google.com",
    "yelp.com",
    "api.weather.gov",
    "weather.gov",
    "ticketmaster.com",
    "app.ticketmaster.com",
    "amadeus.com",
    "developers.amadeus.com",
    "microsoft.com",
    "learn.microsoft.com",
    "graph.microsoft.com",
}


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _normalize_host(value: str) -> str:
    host = str(value or "").strip().lower()
    host = host.removeprefix("http://").removeprefix("https://")
    host = host.split("/", 1)[0]
    return host.lstrip(".")


def _citation_allowlist_domains() -> set[str]:
    allowed = {d for d in DEFAULT_CITATION_ALLOWLIST_DOMAINS if d}
    raw = os.getenv("CITATION_ALLOWLIST_DOMAINS", "")
    if raw.strip():
        extras = {_normalize_host(item) for item in raw.split(",")}
        allowed.update({d for d in extras if d})
    return allowed


def _is_allowed_domain(host: str, allowed_domains: set[str]) -> bool:
    normalized = _normalize_host(host)
    if not normalized:
        return False
    return any(normalized == domain or normalized.endswith(f".{domain}") for domain in allowed_domains)


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class PlanningPreferences(BaseModel):
    """Client preferences that influence planning behavior."""

    risk_tolerance: str = "medium"  # low | medium | high
    quality_mode: str = "high"  # high | balanced | fast
    style: str = "detailed"  # executive | detailed | concise


class PlanningConstraints(BaseModel):
    """Additional planning constraints supplied by the client."""

    accessibility: Optional[str] = None
    must_include: List[str] = Field(default_factory=list)
    must_exclude: List[str] = Field(default_factory=list)


class Citation(BaseModel):
    """Normalized evidence entry for factual claims."""

    url: str
    title: str
    retrieved_at: str
    claim_refs: List[str] = Field(default_factory=list)


class Vendor(BaseModel):
    """Normalized vendor/partner record used in the output."""

    type: str
    name: str
    city: str
    estimated_cost: int
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    website: Optional[str] = None
    source_refs: List[str] = Field(default_factory=list)


class BudgetLine(BaseModel):
    """Budget line item for transparent reconciliation."""

    category: str
    amount: int


class TimelineStep(BaseModel):
    """Execution timeline step."""

    phase: str
    action: str
    owner: str


class RiskItem(BaseModel):
    """Risk register line item."""

    risk: str
    probability: str
    impact: str
    mitigation: str


class EventPlanV2(BaseModel):
    """Canonical structured output for event planning."""

    schema_version: str = "event_plan_v2"
    recommended_plan: Dict[str, Any]
    alternatives: List[Dict[str, Any]] = Field(default_factory=list)
    budget_table: List[BudgetLine]
    timeline: List[TimelineStep]
    risk_register: List[RiskItem]
    vendors: List[Vendor]
    assumptions: List[str]
    citations: List[Citation]
    realtime_intelligence: Dict[str, Any] = Field(default_factory=dict)
    quality_score: float = 0.0


class QualityEvaluation(BaseModel):
    """Evaluation result across mandatory quality gates."""

    passed: bool
    quality_score: float
    gates: Dict[str, Dict[str, Any]]
    failing_gates: List[str] = Field(default_factory=list)


def _model_dump(model: BaseModel) -> Dict[str, Any]:
    """Return dict for pydantic v1/v2 models."""
    if hasattr(model, "model_dump"):
        return model.model_dump()  # type: ignore[attr-defined]
    return model.dict()  # type: ignore[no-any-return]


def normalize_planning_preferences(raw: Any) -> PlanningPreferences:
    """Normalize and sanitize planning preferences from request payload."""
    payload = raw if isinstance(raw, dict) else {}

    risk_tolerance = str(payload.get("risk_tolerance") or "medium").strip().lower()
    if risk_tolerance not in {"low", "medium", "high"}:
        risk_tolerance = "medium"

    quality_mode = str(payload.get("quality_mode") or "high").strip().lower()
    if quality_mode not in {"high", "balanced", "fast"}:
        quality_mode = "high"

    style = str(payload.get("style") or "detailed").strip().lower()
    if style not in {"executive", "detailed", "concise"}:
        style = "detailed"

    return PlanningPreferences(
        risk_tolerance=risk_tolerance,
        quality_mode=quality_mode,
        style=style,
    )


def _normalize_str_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(v).strip() for v in raw if str(v).strip()]
    if isinstance(raw, str):
        return [v.strip() for v in raw.split(",") if v.strip()]
    return []


def normalize_constraints(raw: Any) -> PlanningConstraints:
    """Normalize and sanitize optional constraints from request payload."""
    payload = raw if isinstance(raw, dict) else {}

    accessibility_raw = payload.get("accessibility")
    accessibility = str(accessibility_raw).strip() if accessibility_raw else None

    return PlanningConstraints(
        accessibility=accessibility,
        must_include=_normalize_str_list(payload.get("must_include")),
        must_exclude=_normalize_str_list(payload.get("must_exclude")),
    )


def _extract_urls(text: str) -> List[str]:
    pattern = r"https?://[^\s)\]\">]+"
    seen: set[str] = set()
    urls: List[str] = []
    for url in re.findall(pattern, text or ""):
        clean = url.strip().rstrip(".,;")
        if clean not in seen:
            seen.add(clean)
            urls.append(clean)
    return urls


def _extract_money(label: str, markdown_text: str) -> Optional[int]:
    """Try to extract a numeric dollar amount near a budget label."""
    if not markdown_text:
        return None
    # Match variants like: - Venue: $12,000 or Venue rental cost: $12000
    pattern = rf"{re.escape(label)}[^\n$]*\$\s*([0-9][0-9,]*)"
    match = re.search(pattern, markdown_text, re.IGNORECASE)
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except Exception:
        return None


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _build_budget_table(event_details: Dict[str, Any], markdown_text: str) -> List[BudgetLine]:
    total_budget = _safe_int(event_details.get("budget"), 0)

    venue = _extract_money("Venue", markdown_text)
    if venue is None:
        venue = max(int(total_budget * 0.45), 0)

    catering = _extract_money("Catering", markdown_text)
    if catering is None:
        catering = max(int(total_budget * 0.35), 0)

    equipment = _extract_money("Equipment", markdown_text)
    if equipment is None:
        equipment = max(int(total_budget * 0.10), 0)

    contingency = _extract_money("Contingency", markdown_text)
    if contingency is None:
        used = venue + catering + equipment
        contingency = max(total_budget - used, 0)

    # Ensure we reconcile exactly to provided budget when positive.
    subtotal = venue + catering + equipment + contingency
    if total_budget > 0 and subtotal != total_budget:
        contingency = max(contingency + (total_budget - subtotal), 0)

    return [
        BudgetLine(category="Venue", amount=max(venue, 0)),
        BudgetLine(category="Catering", amount=max(catering, 0)),
        BudgetLine(category="Equipment", amount=max(equipment, 0)),
        BudgetLine(category="Contingency", amount=max(contingency, 0)),
    ]


def _build_timeline(event_details: Dict[str, Any]) -> List[TimelineStep]:
    date_display = str(event_details.get("event_date_display") or event_details.get("tentative_date") or "TBD")
    return [
        TimelineStep(
            phase="Pre-event",
            action="Finalize venue and vendor contracts, lock run-of-show, and collect deposits.",
            owner="Event Operations",
        ),
        TimelineStep(
            phase="Event day",
            action=f"Execute setup, attendee operations, and live coordination for {date_display}.",
            owner="On-site Lead",
        ),
        TimelineStep(
            phase="Post-event",
            action="Coordinate teardown, reconcile invoices, and publish post-event summary.",
            owner="Finance + Operations",
        ),
    ]


def _build_risk_register(markdown_text: str) -> List[RiskItem]:
    risks: List[RiskItem] = [
        RiskItem(
            risk="Vendor cancellation",
            probability="Medium",
            impact="High",
            mitigation="Keep backup vendor shortlist and confirm 72/48/24h before event.",
        ),
        RiskItem(
            risk="Weather disruption",
            probability="Medium",
            impact="Medium",
            mitigation="Prepare indoor fallback and weather-trigger communication template.",
        ),
        RiskItem(
            risk="AV or power failure",
            probability="Low",
            impact="High",
            mitigation="Request redundant equipment and complete technical rehearsal.",
        ),
    ]

    if markdown_text and "parking" in markdown_text.lower():
        risks.append(
            RiskItem(
                risk="Parking and access constraints",
                probability="Medium",
                impact="Medium",
                mitigation="Pre-assign arrival windows and provide alternate transport options.",
            )
        )

    return risks[:5]


def _build_citations(
    markdown_text: str,
    event_details: Dict[str, Any],
    venue_data: Dict[str, Any],
    realtime_intelligence: Optional[Dict[str, Any]] = None,
) -> List[Citation]:
    urls = _extract_urls(markdown_text)

    website = str(venue_data.get("website") or "").strip() if isinstance(venue_data, dict) else ""
    if website.startswith("http") and website not in urls:
        urls.insert(0, website)

    if isinstance(realtime_intelligence, dict):
        sources = realtime_intelligence.get("sources")
        if isinstance(sources, list):
            for source in sources:
                if not isinstance(source, dict):
                    continue
                src_url = str(source.get("url") or "").strip()
                if src_url.startswith("http") and src_url not in urls:
                    urls.append(src_url)

    now_iso = datetime.now(timezone.utc).isoformat()
    citations: List[Citation] = []

    for idx, url in enumerate(urls[:8], start=1):
        citations.append(
            Citation(
                url=url,
                title=f"Source {idx}",
                retrieved_at=now_iso,
                claim_refs=["venue", "budget", "vendors"] if idx == 1 else ["vendors"],
            )
        )

    # Keep at least one citation for user-provided constraints so evidence gate
    # has explicit provenance even when external links are unavailable.
    if not citations:
        topic = str(event_details.get("event_topic") or "event brief")
        citations.append(
            Citation(
                url="internal://user-input",
                title=f"Planner brief for {topic}",
                retrieved_at=now_iso,
                claim_refs=["constraints", "budget"],
            )
        )

    return citations


def _vendor_from_venue_data(event_details: Dict[str, Any], venue_data: Dict[str, Any]) -> Vendor:
    city = str(event_details.get("event_city") or "Unknown")
    estimated_cost = _safe_int(event_details.get("budget"), 0)
    estimated_cost = max(int(estimated_cost * 0.45), 0)

    name = str(venue_data.get("name") or venue_data.get("venue_name") or f"Primary {event_details.get('venue_type') or 'Venue'}")
    return Vendor(
        type="venue",
        name=name,
        city=city,
        estimated_cost=estimated_cost,
        contact_phone=str(venue_data.get("phone") or "") or None,
        contact_email=str(venue_data.get("email") or "") or None,
        website=str(venue_data.get("website") or "") or None,
        source_refs=["venue"],
    )


def _fallback_vendor(event_details: Dict[str, Any], vendor_type: str, cost_ratio: float) -> Vendor:
    city = str(event_details.get("event_city") or "Unknown")
    total_budget = _safe_int(event_details.get("budget"), 0)
    return Vendor(
        type=vendor_type,
        name=f"{city} {vendor_type.title()} Partner",
        city=city,
        estimated_cost=max(int(total_budget * cost_ratio), 0),
        source_refs=["vendors"],
    )


def _build_vendors(event_details: Dict[str, Any], venue_data: Dict[str, Any]) -> List[Vendor]:
    venue = _vendor_from_venue_data(event_details, venue_data or {})
    catering = _fallback_vendor(event_details, "catering", 0.35)
    equipment = _fallback_vendor(event_details, "equipment", 0.10)
    return [venue, catering, equipment]


def build_event_plan_v2(
    event_details: Dict[str, Any],
    plan_markdown: str,
    venue_data: Optional[Dict[str, Any]] = None,
    alternatives: Optional[List[Dict[str, Any]]] = None,
) -> EventPlanV2:
    """Build canonical EventPlanV2 from crew output and normalized context."""
    venue_data = venue_data or {}
    realtime_intelligence = (
        event_details.get("realtime_intelligence")
        if isinstance(event_details.get("realtime_intelligence"), dict)
        else {}
    )

    budget_table = _build_budget_table(event_details, plan_markdown)
    vendors = _build_vendors(event_details, venue_data)
    citations = _build_citations(
        plan_markdown,
        event_details,
        venue_data,
        realtime_intelligence=realtime_intelligence,
    )

    confidence_summary: Dict[str, Any] = {}
    critical_conf = (
        realtime_intelligence.get("critical_field_confidence")
        if isinstance(realtime_intelligence, dict)
        else None
    )
    if isinstance(critical_conf, dict):
        for field in ("price", "availability", "schedule"):
            entry = critical_conf.get(field)
            if isinstance(entry, dict):
                confidence_summary[field] = {
                    "confirmed": bool(entry.get("confirmed")),
                    "score": entry.get("score"),
                    "source_count": entry.get("source_count"),
                }

    recommended_plan = {
        "event_topic": event_details.get("event_topic"),
        "event_description": event_details.get("event_description"),
        "event_city": event_details.get("event_city"),
        "event_date_display": event_details.get("event_date_display") or event_details.get("tentative_date"),
        "venue_type": event_details.get("venue_type"),
        "expected_participants": _safe_int(event_details.get("expected_participants"), 0),
        "summary": "Professional event plan generated with budget, logistics, and risk controls.",
        "realtime_confidence_summary": confidence_summary,
    }

    assumptions = [
        "Quoted vendor pricing is subject to confirmation and contract terms.",
        "Attendee count variance above 10% may require budget and operations rebalancing.",
        "Venue and vendor availability should be revalidated within 14 days of event execution.",
    ]

    constraints = event_details.get("constraints") or {}
    if isinstance(constraints, dict) and constraints.get("accessibility"):
        assumptions.append(f"Accessibility requirement considered: {constraints.get('accessibility')}")
    if isinstance(realtime_intelligence, dict) and not realtime_intelligence.get("minimum_source_requirement_met", False):
        assumptions.append(
            "Critical fields did not reach two-source confirmation in this run; validate price, availability, and schedule before final booking."
        )

    plan = EventPlanV2(
        recommended_plan=recommended_plan,
        alternatives=(alternatives or [])[:2],
        budget_table=budget_table,
        timeline=_build_timeline(event_details),
        risk_register=_build_risk_register(plan_markdown),
        vendors=vendors,
        assumptions=assumptions,
        citations=citations,
        realtime_intelligence=realtime_intelligence,
        quality_score=0.0,
    )
    return plan


def evaluate_quality_gates(plan: EventPlanV2, event_details: Dict[str, Any]) -> QualityEvaluation:
    """Run ASVS-style quality gates over EventPlanV2 output."""
    gates: Dict[str, Dict[str, Any]] = {}

    budget_cap = _safe_int(event_details.get("budget"), 0)
    budget_sum = sum(line.amount for line in plan.budget_table)
    budget_ok = budget_cap <= 0 or (budget_sum == budget_cap and budget_sum >= 0)
    gates["budget_integrity"] = {
        "passed": budget_ok,
        "message": (
            f"Budget reconciled ({budget_sum}/{budget_cap})."
            if budget_ok
            else f"Budget mismatch ({budget_sum}/{budget_cap})."
        ),
    }

    evidence_ok = bool(plan.citations) and all(bool(c.claim_refs) and bool(c.retrieved_at) for c in plan.citations)
    gates["evidence_integrity"] = {
        "passed": evidence_ok,
        "message": "Citations attached to critical claims." if evidence_ok else "Missing or incomplete citations.",
    }

    rec = plan.recommended_plan or {}
    expected_city = str(event_details.get("event_city") or "").strip().lower()
    actual_city = str(rec.get("event_city") or "").strip().lower()
    city_ok = not expected_city or expected_city == actual_city

    must_exclude = []
    constraints = event_details.get("constraints")
    if isinstance(constraints, dict):
        raw = constraints.get("must_exclude")
        if isinstance(raw, list):
            must_exclude = [str(v).strip().lower() for v in raw if str(v).strip()]

    markdown_blob = render_event_plan_markdown(plan).lower()
    exclusion_ok = not any(term and term in markdown_blob for term in must_exclude)
    constraint_ok = city_ok and exclusion_ok
    gates["constraint_integrity"] = {
        "passed": constraint_ok,
        "message": "Hard constraints satisfied." if constraint_ok else "Hard constraint mismatch detected.",
    }

    completeness_ok = bool(plan.recommended_plan) and bool(plan.budget_table) and bool(plan.timeline) and bool(plan.risk_register) and bool(plan.vendors) and bool(plan.assumptions)
    gates["completeness_integrity"] = {
        "passed": completeness_ok,
        "message": "All mandatory sections present." if completeness_ok else "Missing mandatory sections.",
    }

    realtime = event_details.get("realtime_intelligence")
    minimum_met = bool(isinstance(realtime, dict) and realtime.get("minimum_source_requirement_met"))
    enforce_realtime = str(os.getenv("REALTIME_SOURCE_ENFORCEMENT", "true")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    gates["source_crosscheck_integrity"] = {
        "passed": (minimum_met if enforce_realtime else True),
        "message": (
            "Critical fields have at least two-source corroboration."
            if minimum_met
            else (
                "Critical fields need additional cross-source confirmation."
                if enforce_realtime
                else "Cross-source confirmation policy is disabled by configuration."
            )
        ),
    }

    enforce_freshness = _env_bool("SOURCE_FRESHNESS_ENFORCEMENT", True)
    freshness_payload = realtime.get("freshness") if isinstance(realtime, dict) else {}
    stale_sources: List[str] = []
    if isinstance(realtime, dict):
        for source in realtime.get("sources", []):
            if not isinstance(source, dict):
                continue
            if str(source.get("status") or "").strip().lower() != "ok":
                continue
            source_id = str(source.get("id") or "unknown")
            ttl = _safe_int(source.get("ttl_seconds"), 0)
            if ttl <= 0 and isinstance(freshness_payload, dict):
                ttl = _safe_int((freshness_payload.get("source_ttl_seconds") or {}).get(source_id), 0)
            if ttl <= 0:
                ttl = _safe_int(os.getenv("REALTIME_SOURCE_FRESHNESS_SECONDS"), 1800)

            retrieved = _parse_iso_datetime(source.get("retrieved_at"))
            if retrieved is None:
                stale_sources.append(source_id)
                continue

            age_seconds = int((datetime.now(timezone.utc) - retrieved).total_seconds())
            if age_seconds > ttl:
                stale_sources.append(source_id)

    freshness_ok = len(stale_sources) == 0
    gates["source_freshness_integrity"] = {
        "passed": (freshness_ok if enforce_freshness else True),
        "message": (
            "All successful real-time sources are within freshness TTL."
            if freshness_ok
            else f"Stale source snapshots detected: {', '.join(sorted(set(stale_sources)))}."
        )
        if enforce_freshness
        else "Source freshness enforcement is disabled by configuration.",
    }

    enforce_citation_allowlist = _env_bool("CITATION_SOURCE_ALLOWLIST_ENFORCED", True)
    allowlist_domains = _citation_allowlist_domains()
    disallowed_citations: List[str] = []
    for citation in plan.citations:
        url = str(citation.url or "").strip()
        if not url:
            disallowed_citations.append("<empty>")
            continue
        if url.startswith("internal://"):
            continue
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            disallowed_citations.append(url)
            continue
        hostname = parsed.hostname or ""
        if not _is_allowed_domain(hostname, allowlist_domains):
            disallowed_citations.append(url)

    citation_ok = len(disallowed_citations) == 0
    sample_disallowed = ", ".join(disallowed_citations[:3])
    gates["citation_source_integrity"] = {
        "passed": (citation_ok if enforce_citation_allowlist else True),
        "message": (
            "Citation URLs satisfy source allowlist policy."
            if citation_ok
            else f"Disallowed citation source(s) detected: {sample_disallowed}"
        )
        if enforce_citation_allowlist
        else "Citation source allowlist enforcement is disabled by configuration.",
    }

    failing = [name for name, result in gates.items() if not result.get("passed")]
    quality_score = max(0.0, 100.0 - (25.0 * len(failing)))

    # Reward stronger evidence density in high-quality outputs.
    if len(plan.citations) >= 3:
        quality_score = min(100.0, quality_score + 5.0)

    return QualityEvaluation(
        passed=(len(failing) == 0),
        quality_score=quality_score,
        gates=gates,
        failing_gates=failing,
    )


def render_event_plan_markdown(plan: EventPlanV2) -> str:
    """Render EventPlanV2 into client-readable markdown."""
    rec = plan.recommended_plan or {}

    lines: List[str] = []
    lines.append("# Professional Event Plan")
    lines.append("")
    lines.append("## Recommended Plan")
    lines.append(f"- Event: {rec.get('event_topic') or 'N/A'}")
    lines.append(f"- Description: {rec.get('event_description') or 'N/A'}")
    lines.append(f"- City: {rec.get('event_city') or 'N/A'}")
    lines.append(f"- Date: {rec.get('event_date_display') or 'N/A'}")
    lines.append(f"- Venue Type: {rec.get('venue_type') or 'N/A'}")
    lines.append(f"- Attendees: {rec.get('expected_participants') or 0}")
    lines.append("")

    realtime_summary = rec.get("realtime_confidence_summary")
    if isinstance(realtime_summary, dict) and realtime_summary:
        lines.append("## Real-Time Confidence")
        for field in ("price", "availability", "schedule"):
            entry = realtime_summary.get(field)
            if not isinstance(entry, dict):
                continue
            status = "confirmed" if entry.get("confirmed") else "needs review"
            score = entry.get("score")
            count = entry.get("source_count")
            lines.append(f"- {field.title()}: {status} (score: {score}, sources: {count})")
        lines.append("")

    if plan.alternatives:
        lines.append("## Alternatives")
        for idx, alt in enumerate(plan.alternatives[:2], start=1):
            lines.append(f"### Option {idx}")
            lines.append(f"- Summary: {alt.get('summary') or 'N/A'}")
            lines.append(f"- Tradeoff: {alt.get('tradeoff') or 'N/A'}")
        lines.append("")

    lines.append("## Budget Breakdown")
    total = 0
    for item in plan.budget_table:
        lines.append(f"- {item.category}: ${item.amount:,}")
        total += item.amount
    lines.append(f"- Total: ${total:,}")
    lines.append("")

    lines.append("## Timeline")
    for step in plan.timeline:
        lines.append(f"- {step.phase}: {step.action} (Owner: {step.owner})")
    lines.append("")

    lines.append("## Vendors")
    for vendor in plan.vendors:
        lines.append(
            f"- {vendor.type.title()}: {vendor.name} | City: {vendor.city} | Estimated cost: ${vendor.estimated_cost:,}"
        )
        if vendor.website:
            lines.append(f"  - Website: {vendor.website}")
        if vendor.contact_phone:
            lines.append(f"  - Phone: {vendor.contact_phone}")
        if vendor.contact_email:
            lines.append(f"  - Email: {vendor.contact_email}")
    lines.append("")

    lines.append("## Risk Register")
    for risk in plan.risk_register:
        lines.append(
            f"- {risk.risk} | Probability: {risk.probability} | Impact: {risk.impact} | Mitigation: {risk.mitigation}"
        )
    lines.append("")

    lines.append("## Assumptions")
    for assumption in plan.assumptions:
        lines.append(f"- {assumption}")
    lines.append("")

    lines.append("## Citations")
    for citation in plan.citations:
        refs = ", ".join(citation.claim_refs)
        lines.append(
            f"- {citation.title}: {citation.url} (retrieved: {citation.retrieved_at}; claims: {refs})"
        )
    lines.append("")
    lines.append(f"## Quality Score\n- Score: {plan.quality_score:.1f}/100")

    return "\n".join(lines).strip() + "\n"


def event_plan_to_dict(plan: EventPlanV2) -> Dict[str, Any]:
    """Serialize EventPlanV2 in pydantic v1/v2 compatible form."""
    return _model_dump(plan)


def quality_eval_to_dict(evaluation: QualityEvaluation) -> Dict[str, Any]:
    """Serialize QualityEvaluation in pydantic v1/v2 compatible form."""
    return _model_dump(evaluation)


def compute_grounding_score(
    answer_markdown: str,
    *,
    plan_json: Optional[Dict[str, Any]] = None,
    event_details: Optional[Dict[str, Any]] = None,
) -> float:
    """Estimate grounding confidence for follow-up answers (0-100)."""
    text = (answer_markdown or "").lower()
    score = 0.0

    if text:
        score += 20.0

    # Reward explicit references and numbers.
    if _extract_urls(answer_markdown):
        score += 25.0
    if re.search(r"\$\s*[0-9]", answer_markdown or ""):
        score += 15.0

    if event_details:
        city = str(event_details.get("event_city") or "").strip().lower()
        topic = str(event_details.get("event_topic") or "").strip().lower()
        if city and city in text:
            score += 15.0
        if topic and topic in text:
            score += 10.0

    citations = []
    if isinstance(plan_json, dict):
        raw_citations = plan_json.get("citations")
        if isinstance(raw_citations, list):
            citations = raw_citations

    if citations:
        score += min(15.0, float(len(citations)) * 5.0)

    return max(0.0, min(100.0, score))
