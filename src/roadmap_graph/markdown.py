"""A small, safe Markdown-to-HTML converter for notes shown in the HTML view.

Covers what roadmap notes use: headings, paragraphs, nested bullet and numbered lists, pipe tables,
fenced code, inline code, bold, italics and links. Everything else is escaped text.
"""
from __future__ import annotations

import html
import os
import re
from pathlib import Path

_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])")


def link_target(target: str, source: Path | None, views_dir: Path | None) -> str:
    """A link usable from the views folder: web links unchanged, file links re-based."""
    if re.match(r"^[a-z]+:", target) or target.startswith("#") or source is None or views_dir is None:
        return target
    path, _, anchor = target.partition("#")
    resolved = (source.parent / path).resolve()
    rel = Path(os.path.relpath(resolved, views_dir.resolve())).as_posix()
    return rel + (f"#{anchor}" if anchor else "")


def inline(text: str, source: Path | None = None, views_dir: Path | None = None) -> str:
    codes: list[str] = []

    def keep_code(match: re.Match) -> str:
        codes.append(f"<code>{html.escape(match.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = _CODE.sub(keep_code, text)
    links: list[str] = []

    def keep_link(match: re.Match) -> str:
        href = html.escape(link_target(match.group(2), source, views_dir), quote=True)
        links.append(f'<a href="{href}">{html.escape(match.group(1))}</a>')
        return f"\x01{len(links) - 1}\x01"

    text = _LINK.sub(keep_link, text)
    text = html.escape(text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = _ITALIC.sub(r"<em>\1</em>", text)
    text = re.sub("\x01(\\d+)\x01", lambda m: links[int(m.group(1))], text)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], text)


def to_html(text: str, source: Path | None = None, views_dir: Path | None = None) -> str:
    lines = text.splitlines()
    out: list[str] = []
    para: list[str] = []
    list_stack: list[tuple[int, str]] = []  # (indent, "ul"|"ol")
    i = 0

    def flush_para() -> None:
        if para:
            out.append("<p>" + inline(" ".join(para), source, views_dir) + "</p>")
            para.clear()

    def close_lists(indent: int = -1) -> None:
        while list_stack and list_stack[-1][0] > indent:
            out.append(f"</li></{list_stack.pop()[1]}>")

    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if stripped.startswith("```"):
            flush_para()
            close_lists()
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
            i += 1
            continue
        if not stripped:
            flush_para()
            i += 1
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_para()
            close_lists()
            level = min(6, len(heading.group(1)) + 2)
            out.append(f"<h{level}>{inline(heading.group(2), source, views_dir)}</h{level}>")
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            flush_para()
            close_lists()
            header = [c.strip() for c in stripped.strip("|").split("|")]
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(c, source, views_dir)}</th>" for c in header) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c, source, views_dir)}</td>" for c in row) + "</tr>" for row in rows)
                       + "</tbody></table>")
            continue
        item = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", raw)
        if item:
            flush_para()
            indent = len(item.group(1).replace("\t", "    "))
            tag = "ol" if item.group(2)[0].isdigit() else "ul"
            if not list_stack or indent > list_stack[-1][0]:
                out.append(f"<{tag}><li>")
                list_stack.append((indent, tag))
            else:
                close_lists(indent)
                if list_stack and list_stack[-1][0] == indent:
                    out.append("</li><li>")
                else:
                    out.append(f"<{tag}><li>")
                    list_stack.append((indent, tag))
            out.append(inline(item.group(3), source, views_dir))
            i += 1
            continue
        if list_stack and raw.startswith(" "):
            out.append(" " + inline(stripped, source, views_dir))
            i += 1
            continue
        close_lists()
        para.append(stripped)
        i += 1
    flush_para()
    close_lists()
    return "".join(out)
