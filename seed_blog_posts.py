"""Seed initial blog posts for the Event Planner AI blog.

Usage (from project root):

    python seed_blog_posts.py

Requires that the database and migrations are already set up and that
BlogPost exists in models.py.
"""

from datetime import datetime

from app import app
from models import db, BlogPost


def upsert_post(slug: str, **kwargs) -> BlogPost:
    """Create or update a blog post by slug.

    This lets you safely re-run the script without creating duplicates.
    """
    post = BlogPost.query.filter_by(slug=slug).first()
    if post is None:
        post = BlogPost(slug=slug)
        db.session.add(post)

    for key, value in kwargs.items():
        setattr(post, key, value)

    return post


def seed() -> None:
    now = datetime.utcnow()

    # Only seed the "Getting Started" article; the other two posts have been removed
    # from the live site and are no longer created here.
    posts = [
        upsert_post(
            slug="getting-started-with-event-planner-ai",
            title="Getting Started with Event Planner AI",
            summary=(
                "How to brief the AI so your first event plan is actually useful—"
                "and not just generic marketing fluff."
            ),
            content_markdown="""
## Why the brief matters

The quality of your event plan depends heavily on the quality of your brief. 
A strong brief tells Event Planner AI exactly what kind of experience you want to create.

Start with:

- **Goal** – what success looks like (e.g., pipeline, NPS, retention).
- **Audience** – who you’re hosting and what they care about.
- **City + date or range** – so venue and logistics recommendations are realistic.
- **Budget + headcount** – even rough ranges are better than nothing.
- **Format** – keynote, breakouts, workshop, offsite, or hybrid.

## A simple starter prompt you can reuse

When you start a new event, you can paste something like:

> We’re planning a [type of event] in [city] for [X] attendees around [date/range] 
> with a budget of [budget]. Our primary goal is [goal]. Our audience is [who they are] 
> and they care most about [what matters].

Then let Event Planner AI ask follow-up questions. Treat it like a strategist in the room, 
not a form you have to complete perfectly on the first try.

## What you’ll get back

A good brief usually gives you:

- A clear **run-of-show** with timings.
- Suggested **venue types** and layout ideas.
- A first-pass **budget breakdown**.
- Draft **invite and reminder emails**.

From there, you can keep iterating: “make this more executive-friendly”, 
“adapt this for an EMEA audience”, or “tighten the agenda to 90 minutes”.
""".strip(),
            published_at=now,
            is_published=True,
        ),
    ]

    db.session.commit()
    print(f"Seeded {len(posts)} blog posts.")


if __name__ == "__main__":
    with app.app_context():
        seed()
