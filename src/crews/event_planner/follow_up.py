"""Follow-up answer helper for Event Planner AI.

Provides a lightweight way to answer user questions about an already-generated
event plan using the stored markdown and venue data, without re-running the
full multi-agent crew.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import os
import requests

from src.utils.logger import LOGGER


logger = LOGGER

# Configuration for OpenAI as the LLM provider for follow-ups.
# We intentionally keep this minimal and use the HTTP API directly so we
# don't depend on any specific Python client version.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_API_BASE = os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

if not OPENAI_API_KEY:
    # We only log here; a hard failure is raised later at call time so tests
    # can still import the module without configuration.
    logger.error("OPENAI_API_KEY is required for follow-up answers but is not set")


@dataclass
class ConversationTurn:
    role: str  # "user" or "assistant"
    content: str


@dataclass
class VariantConfig:
    """Configuration for a single answer variant style."""

    id: str
    label: str
    description: str
    style_instruction: str
    temperature: float


@dataclass
class VariantAnswer:
    """Container for a single variant answer.

    The backend uses this to structure multiple answers that can be rendered
    ChatGPT-style as separate options in the UI.
    """

    id: str
    label: str
    description: str
    markdown: str


def _build_messages(
    event_markdown: str,
    venue_data: Optional[Dict[str, Any]],
    question: str,
    history: Optional[List[ConversationTurn]] = None,
    event_details: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """Construct chat messages for the follow-up question.

    We keep this intentionally tight and instruct the model to stay grounded
    in the existing plan instead of inventing new venues, vendors, or prices.
    """

    venue_lines: List[str] = []
    if venue_data:
        for key, value in venue_data.items():
            label = key.replace("_", " ").title()
            venue_lines.append(f"- {label}: {value}")

    venue_block = "\n".join(venue_lines) if venue_lines else "(No structured venue data available.)"

    # Optional high-level event context including unified date model
    event_meta_lines: List[str] = []
    if event_details:
        topic = event_details.get("event_topic") or "(unknown topic)"
        city = event_details.get("event_city") or "(unknown city)"
        date_display = event_details.get("event_date_display") or event_details.get("tentative_date") or "(unspecified date)"
        mode = event_details.get("event_date_mode") or "single"
        event_meta_lines.append(f"- Topic: {topic}")
        event_meta_lines.append(f"- City: {city}")
        event_meta_lines.append(f"- Date or date range: {date_display} (mode: {mode})")
        if mode == "range":
            start = event_details.get("event_start_date") or "?"
            end = event_details.get("event_end_date") or "?"
            event_meta_lines.append(f"- Raw date window: {start} to {end}")

    event_meta_block = "\n".join(event_meta_lines) if event_meta_lines else "(No structured event metadata available.)"

    system_prompt = (
        "You are the Event Planner AI. You are answering follow-up questions "
        "about an event plan that has already been generated.\n\n"
        "You MUST stay grounded in the provided event plan and venue details. "
        "Do not invent new venues, vendors, or specific prices that are not "
        "supported by the existing plan. You may summarize, clarify, "
        "re-structure, or reasonably extend existing sections (e.g., more "
        "detail on risks and contingency, alternative scheduling options, "
        "or high-level budget scenarios), but avoid fabricating new "
        "logistics or costs.\n\n"
        "When reasoning about scheduling, use the provided event date or date "
        "range. Do not change the event dates; instead, explain implications "
        "or suggest high-level alternative scenarios without fabricating new "
        "bookings.\n\n"
        "Respond in clear, concise Markdown with headings and bullet points "
        "where appropriate."
    )

    context_block = (
        "# Event Metadata\n"
        f"{event_meta_block}\n\n"
        "# Event Plan (Markdown)\n"
        f"{event_markdown}\n\n"
        "# Venue Details (parsed)\n"
        f"{venue_block}\n"
    )

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "Here is the existing event plan and venue information. "
                "Use this as the only factual source for your answers.\n\n"
                f"{context_block}"
            ),
        },
    ]

    # Include a short slice of prior Q&A to preserve local context, if provided
    if history:
        # Only keep the last few turns to avoid blowing up context
        for turn in history[-6:]:
            messages.append({"role": turn.role, "content": turn.content})

    # New follow-up question
    messages.append({
        "role": "user",
        "content": (
            "Now answer this follow-up question based ONLY on the above "
            "information. If the user asks for something that would require "
            "new venues, vendors, or prices, explain the limitation and give "
            "a high-level suggestion instead.\n\n"
            f"User question: {question}"
        ),
    })

    return messages


def _default_variant_configs() -> List[VariantConfig]:
    """Return the default 3-style configuration for follow-up variants.

    These are intentionally concise descriptions so they can be surfaced
    directly in the UI as labels.
    """

    return [
        VariantConfig(
            id="variant_1",
            label="Option 1 – Direct answer",
            description="Short, focused response that goes straight to the point.",
            style_instruction=(
                "Respond concisely and directly. Start with the key answer in 1–2 "
                "sentences, then add only the most important supporting details."
            ),
            temperature=0.3,
        ),
        VariantConfig(
            id="variant_2",
            label="Option 2 – Step-by-step explanation",
            description="More detailed, with a clear breakdown of reasoning.",
            style_instruction=(
                "Explain your reasoning step by step. Use short headings and bullet "
                "points where helpful so the user can follow the logic."
            ),
            temperature=0.25,
        ),
        VariantConfig(
            id="variant_3",
            label="Option 3 – Creative angle",
            description="Alternative framing with examples or analogies.",
            style_instruction=(
                "Answer from a slightly different angle. Use examples, analogies, or "
                "alternative phrasings to make the explanation intuitive."
            ),
            temperature=0.6,
        ),
    ]


def generate_multi_variant_answers_for_messages(
    *,
    messages: List[Dict[str, str]],
    model: str | None = None,
    variants: Optional[List[VariantConfig]] = None,
) -> List[VariantAnswer]:
    """Generic helper to generate multiple variants for any chat messages.

    Other endpoints (for example, generic workflow runs) can reuse this by
    constructing their own `messages` list and passing a custom variants
    configuration if desired.
    """
    if not OPENAI_API_KEY:
        raise RuntimeError(
            "OPENAI_API_KEY is not set; cannot generate multi-variant answers using OpenAI."
        )

    if not messages:
        raise ValueError("messages is required for multi-variant generation")

    variant_confs = variants or _default_variant_configs()
    answers: List[VariantAnswer] = []

    for config in variant_confs:
        # For each variant, append a short style instruction as an extra user
        # message so we keep the same factual context but nudge formatting.
        variant_messages = list(messages)
        variant_messages.append(
            {
                "role": "user",
                "content": (
                    "When answering the follow-up question above, follow this "
                    "style guideline: " + config.style_instruction
                ),
            }
        )

        try:
            response = requests.post(
                f"{OPENAI_API_BASE.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model or OPENAI_MODEL,
                    "messages": variant_messages,
                    "temperature": config.temperature,
                    "stream": False,
                },
                timeout=60,
            )
            response.raise_for_status()
            data = response.json()
            choices = data.get("choices") or []
            if not choices:
                raise RuntimeError("OpenAI response contained no choices")
            content = (choices[0].get("message") or {}).get("content") or ""
            markdown = content.strip()
        except Exception as e:  # noqa: BLE001
            logger.error(
                "Failed to generate multi-variant answer %s via OpenAI: %s",
                config.id,
                e,
                exc_info=True,
            )
            raise

        answers.append(
            VariantAnswer(
                id=config.id,
                label=config.label,
                description=config.description,
                markdown=markdown,
            )
        )

    return answers


def generate_multi_variant_follow_up_answers(
    *,
    event_markdown: str,
    venue_data: Optional[Dict[str, Any]],
    question: str,
    history: Optional[List[ConversationTurn]] = None,
    model: str | None = None,
    event_details: Optional[Dict[str, Any]] = None,
    variants: Optional[List[VariantConfig]] = None,
) -> List[VariantAnswer]:
    """Generate multiple stylistic variants of a follow-up answer.

    This uses the same factual context (existing plan + venue details) but
    applies small style instructions and temperature differences per variant.
    The function is designed so that callers can still fall back to a single
    answer by picking the first variant.
    """
    if not event_markdown:
        raise ValueError("event_markdown is required for follow-up answers")

    if not question or not question.strip():
        raise ValueError("question is required for follow-up answers")

    base_messages = _build_messages(event_markdown, venue_data, question, history, event_details)
    return generate_multi_variant_answers_for_messages(
        messages=base_messages,
        model=model,
        variants=variants,
    )


def generate_follow_up_answer(
    *,
    event_markdown: str,
    venue_data: Optional[Dict[str, Any]],
    question: str,
    history: Optional[List[ConversationTurn]] = None,
    model: str | None = None,
    event_details: Optional[Dict[str, Any]] = None,
) -> str:
    """Backwards-compatible single-variant follow-up answer helper.

    This wraps :func:`generate_multi_variant_follow_up_answers` and returns the
    first variant's markdown so existing callers do not have to change.
    """
    variants = generate_multi_variant_follow_up_answers(
        event_markdown=event_markdown,
        venue_data=venue_data,
        question=question,
        history=history,
        model=model,
        event_details=event_details,
    )
    if not variants:
        raise RuntimeError("Expected at least one follow-up answer variant, got none")
    return variants[0].markdown
