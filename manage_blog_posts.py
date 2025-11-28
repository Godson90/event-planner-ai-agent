"""Simple CLI for managing blog posts.

Usage examples (from project root):

  # Add or update a post with inline content
  python manage_blog_posts.py add \
      --slug my-first-post \
      --title "My First Post" \
      --summary "Short summary" \
      --content "# Hello world\nThis is my first post."

  # Add or update a post using a Markdown file for the body
  python manage_blog_posts.py add \
      --slug my-first-post \
      --title "My First Post" \
      --summary "Short summary" \
      --content-file path/to/post.md

By default, posts are created as published with published_at set to now (UTC).
Use --draft to create as an unpublished draft.
"""

import argparse
from pathlib import Path
from typing import Optional

from app import app
from models import db, BlogPost, utcnow


def _read_content(content: Optional[str], content_file: Optional[str]) -> str:
    if content_file:
        path = Path(content_file)
        text = path.read_text(encoding="utf-8")
        return text
    if content:
        return content
    raise SystemExit("You must provide either --content or --content-file")


def cmd_add(args: argparse.Namespace) -> None:
    """Add or update a blog post identified by slug."""
    content_markdown = _read_content(args.content, args.content_file)

    with app.app_context():
        post = BlogPost.query.filter_by(slug=args.slug).first()
        is_new = post is None
        if is_new:
            post = BlogPost(slug=args.slug)
            db.session.add(post)

        # Required fields
        post.title = args.title
        post.summary = args.summary
        post.content_markdown = content_markdown

        # Publication flags
        post.is_published = not args.draft
        if args.set_published_at_now:
            post.published_at = utcnow()
        elif not post.published_at:
            # Default for new posts if not explicitly set
            post.published_at = utcnow()

        db.session.commit()

        status = "created" if is_new else "updated"
        print(f"Post {status}: id={post.id}, slug={post.slug}, published={post.is_published}")


def cmd_list(args: argparse.Namespace) -> None:
    """List blog posts.

    By default, only published posts are shown. Use --all to include drafts.
    """
    with app.app_context():
        query = BlogPost.query
        if not args.all:
            query = query.filter_by(is_published=True)
        if args.slug:
            query = query.filter_by(slug=args.slug)

        posts = query.order_by(BlogPost.published_at.desc().nullslast()).all()
        if not posts:
            print("No blog posts found.")
            return

        for post in posts:
            status = "published" if post.is_published else "draft"
            print(f"- id={post.id} slug={post.slug} [{status}] title={post.title}")


def cmd_delete(args: argparse.Namespace) -> None:
    """Delete a blog post by slug."""
    with app.app_context():
        post = BlogPost.query.filter_by(slug=args.slug).first()
        if not post:
            print(f"No blog post found with slug '{args.slug}'.")
            return

        db.session.delete(post)
        db.session.commit()
        print(f"Deleted blog post id={post.id}, slug={post.slug}.")


def cmd_show(args: argparse.Namespace) -> None:
    """Show details and markdown content for a single blog post."""
    with app.app_context():
        post = BlogPost.query.filter_by(slug=args.slug).first()
        if not post:
            print(f"No blog post found with slug '{args.slug}'.")
            return

        status = "published" if post.is_published else "draft"
        print(f"id       : {post.id}")
        print(f"slug     : {post.slug}")
        print(f"title    : {post.title}")
        print(f"summary  : {post.summary}")
        print(f"status   : {status}")
        print(f"published: {post.published_at}")
        print("\n--- content_markdown ---\n")
        # Print raw markdown so it can be piped into an editor or viewer
        print(post.content_markdown or "<empty>")


def cmd_modify(args: argparse.Namespace) -> None:
    """Modify only the markdown content for an existing blog post.

    You typically use this after editing the underlying Markdown file; this
    command will re-import the file contents into the database.
    """
    content_markdown = _read_content(args.content, args.content_file)

    with app.app_context():
        post = BlogPost.query.filter_by(slug=args.slug).first()
        if not post:
            raise SystemExit(f"No blog post found with slug '{args.slug}'.")

        post.content_markdown = content_markdown
        db.session.commit()
        print(f"Post content updated: id={post.id}, slug={post.slug}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage blog posts from the command line.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # add
    add_parser = subparsers.add_parser("add", help="Add or update a blog post (upsert by slug)")
    add_parser.add_argument("--slug", required=True, help="Unique slug for the blog post")
    add_parser.add_argument("--title", required=True, help="Title of the blog post")
    add_parser.add_argument("--summary", required=True, help="Short summary for listings/SEO")
    add_parser.add_argument(
        "--content",
        help="Markdown content provided inline (mutually exclusive with --content-file)",
    )
    add_parser.add_argument(
        "--content-file",
        help="Path to a Markdown file containing the post body (mutually exclusive with --content)",
    )
    add_parser.add_argument(
        "--draft",
        action="store_true",
        help="Create/update the post as a draft (is_published = False)",
    )
    add_parser.add_argument(
        "--set-published-at-now",
        action="store_true",
        help="Force published_at to the current UTC time (even for existing posts)",
    )
    add_parser.set_defaults(func=cmd_add)

    # list
    list_parser = subparsers.add_parser("list", help="List blog posts")
    list_parser.add_argument(
        "--all",
        action="store_true",
        help="Include drafts as well as published posts",
    )
    list_parser.add_argument(
        "--slug",
        help="Filter by a specific slug",
    )
    list_parser.set_defaults(func=cmd_list)

    # show
    show_parser = subparsers.add_parser("show", help="Show a single blog post and its markdown")
    show_parser.add_argument(
        "--slug",
        required=True,
        help="Slug of the blog post to show",
    )
    show_parser.set_defaults(func=cmd_show)

    # modify
    modify_parser = subparsers.add_parser(
        "modify",
        help=(
            "Update only the markdown content of an existing blog post "
            "(typically from a Markdown file)"
        ),
    )
    modify_parser.add_argument(
        "--slug",
        required=True,
        help="Slug of the blog post to modify",
    )
    modify_parser.add_argument(
        "--content",
        help="Markdown content provided inline (mutually exclusive with --content-file)",
    )
    modify_parser.add_argument(
        "--content-file",
        help=(
            "Path to a Markdown file containing the updated post body "
            "(mutually exclusive with --content)"
        ),
    )
    modify_parser.set_defaults(func=cmd_modify)

    # delete
    delete_parser = subparsers.add_parser("delete", help="Delete a blog post by slug")
    delete_parser.add_argument(
        "--slug",
        required=True,
        help="Slug of the blog post to delete",
    )
    delete_parser.set_defaults(func=cmd_delete)

    return parser


def main(argv: Optional[list[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
