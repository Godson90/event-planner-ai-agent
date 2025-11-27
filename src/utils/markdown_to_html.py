"""Simple markdown to HTML converter for event planning output."""
import re
from html import escape


def markdown_to_html(markdown_text: str) -> str:
    """
    Convert markdown text to clean HTML.

    Args:
        markdown_text: Markdown formatted text

    Returns:
        HTML formatted string
    """
    if not markdown_text:
        return '<p>No content available.</p>'

    lines = markdown_text.split('\n')
    html_parts = []
    in_list = False
    current_paragraph = []

    for line in lines:
        stripped = line.strip()

        # Skip empty lines
        if not stripped:
            if current_paragraph:
                html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
                current_paragraph = []
            continue

        # Headers
        if stripped.startswith('### '):
            if current_paragraph:
                html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
                current_paragraph = []
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            html_parts.append(f'<h3>{_format_inline(stripped[4:])}</h3>')
            continue

        if stripped.startswith('## '):
            if current_paragraph:
                html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
                current_paragraph = []
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            html_parts.append(f'<h2>{_format_inline(stripped[3:])}</h2>')
            continue

        if stripped.startswith('# '):
            if current_paragraph:
                html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
                current_paragraph = []
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            html_parts.append(f'<h1>{_format_inline(stripped[2:])}</h1>')
            continue

        # List items
        if re.match(r'^[\*\-\d]+\.?\s+', stripped):
            if current_paragraph:
                html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
                current_paragraph = []
            if not in_list:
                html_parts.append('<ul>')
                in_list = True
            content = re.sub(r'^[\*\-\d]+\.?\s+', '', stripped)
            html_parts.append(f'<li>{_format_inline(content)}</li>')
            continue

        # Regular text
        if in_list:
            html_parts.append('</ul>')
            in_list = False
        current_paragraph.append(stripped)

    # Close any open tags
    if current_paragraph:
        html_parts.append(f'<p>{_format_inline(" ".join(current_paragraph))}</p>')
    if in_list:
        html_parts.append('</ul>')

    return '\n'.join(html_parts)


def _format_inline(text: str) -> str:
    """
    Format inline markdown elements (bold, italic, links) on escaped text.

    All HTML special characters are escaped first so that only the minimal
    set of allowed tags we emit here can appear in the final output.
    """
    # Escape HTML to prevent injection, then selectively re-introduce safe tags.
    safe_text = escape(text, quote=True)

    # Links [text](url) - process first on the escaped text
    def _render_link(match: re.Match) -> str:
        label = match.group(1)
        href = match.group(2).strip()

        # Basic scheme allow-list: http, https, mailto. Block obvious script/data schemes.
        if re.match(r'^(javascript:|data:|vbscript:)', href, flags=re.IGNORECASE):
            return escape(label, quote=True)

        safe_href = escape(href, quote=True)
        safe_label = escape(label, quote=True)
        return f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer">{safe_label}</a>'

    safe_text = re.sub(
        r'\[([^\]]+)\]\(([^)]+)\)',
        _render_link,
        safe_text,
    )

    # Bold **text**
    safe_text = re.sub(
        r'\*\*([^*]+)\*\*',
        lambda m: f'<strong>{m.group(1)}</strong>',
        safe_text,
    )

    # Italic *text* (only single asterisks)
    safe_text = re.sub(
        r'(?<!\*)\*(?!\*)([^*]+)\*(?!\*)',
        lambda m: f'<em>{m.group(1)}</em>',
        safe_text,
    )

    # Inline code `text`
    safe_text = re.sub(
        r'`([^`]+)`',
        lambda m: f'<code>{m.group(1)}</code>',
        safe_text,
    )

    return safe_text
