"""Locate evidence and its immediate context in a local PDF edition."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache

import pymupdf

from services.citation_integrity import Comparison, SpanFilter, compare, exact_span, normalize


@dataclass(frozen=True)
class LocatedPassage:
    page: int
    text: str
    span: tuple[int, int]
    toc: tuple[str, ...]
    conflict: str | None
    exact: bool


_RADIUS = 3
_BATCH = 24
_LANGUAGE_TITLE = re.compile(r"texto (?:grego|latino|hebraico|siriaco)(?: (?:de|do|da|dos|das) .{1,65})?", re.I)
_EDITORIAL = re.compile(
    r"(?:introducao|apresentacao|prefacio|prologo do editor|teses caracteristicas de .+|nota (?:do|da) "
    r"(?:editor[a]?|tradutor[a]?)|notas(?: explicativas| finais)?|bibliografia)(?: geral)?"
)


def _page_text(page, number: int) -> str:
    parts = []
    for _, top, _, bottom, text, _, kind in page.get_text("blocks"):
        if kind != 0:
            continue
        # Strip the running folio only when both its position and value agree.
        if text.strip() == str(number) and (top > .90 * page.rect.height or bottom < .07 * page.rect.height):
            continue
        parts.append(text.strip())
    return "\n".join(parts)


@lru_cache(maxsize=12)
def _window(path: str, mtime_ns: int, size: int, first: int, last: int):
    """Cache bounded text windows, never open documents or entire large PDFs."""
    del mtime_ns, size
    with pymupdf.open(path) as doc:
        pages = {
            n: _page_text(doc[n - 1], n)
            for n in range(max(1, first - _RADIUS), min(len(doc), last + 1) + 1)
        }
        return len(doc), doc.get_toc(), pages


def _section(toc, pages: dict[int, str], page: int, position: int) -> tuple[str, ...]:
    stack = []
    last_heading = 0
    # A bookmark points to a page, not necessarily to its first line. Only a
    # standalone printed heading locates the boundary within that page.
    headings = {}
    if toc:
        for line in re.finditer(r"[^\n]+", pages.get(page, "")):
            key = normalize(line[0], keep_numbers=True)
            if key:
                headings.setdefault(key, line.start())
    for depth, title, number in toc:
        if not 1 <= number <= page:
            continue
        if number == page and headings.get(normalize(title, keep_numbers=True), 0) > position:
            continue
        last_heading = max(last_heading, number)
        while stack and stack[-1][0] >= depth:
            stack.pop()
        stack.append((depth, title))
    # An unbookmarked original can follow the translation's last chapter.
    # Use the printed title only when it starts after the latest bookmark.
    for n in range(page, max(last_heading, page - _RADIUS - 1), -1):
        title = pages.get(n, "").lstrip().partition("\n")[0].strip()
        if title and not title.endswith((".", "?", "!")) and _LANGUAGE_TITLE.fullmatch(normalize(title)):
            return (title,)
    if stack:
        return tuple(title for _, title in stack)

    # A standalone heading at the top can span several pages. Stop at a new
    # heading instead of labelling the subsequent letter as editorial matter.
    for number in range(page, max(0, page - _RADIUS - 1), -1):
        lines = [line.strip() for line in pages.get(number, "").splitlines() if line.strip()]
        for line in lines[:2]:
            if _EDITORIAL.fullmatch(normalize(line)):
                return (line,)
        if lines and lines[0].isupper() and len(lines[0]) > 4:
            break
    return ()


def _relevant(query: str, evidence: str) -> bool:
    """Reject an incidental polarity change in a loosely related sentence."""
    if len(evidence) > max(320, 4 * len(query)):
        return False
    q, source = normalize(query), normalize(evidence)
    if q in source:
        return True
    if any(char.isdigit() for char in q):
        quantity = r"\b\d+\b"
        if re.sub(quantity, "#", q) in re.sub(quantity, "#", source):
            return True
    terms = {w for w in q.split() if len(w) >= 3 and not w.isdecimal() and w != "nao"}
    common = terms.intersection(source.split())
    return len(common) >= 2 and len(common) * 4 >= len(terms) * 3


def _on_page(pages, toc, number, query, excerpt, accept=None):
    # Look behind the boundary for a negator, clitic or hyphenated word.
    # Include the following page only as far as needed for a spanning quote.
    previous = pages.get(number - 1, "")
    current = pages[number]
    following = pages.get(number + 1, "")
    # Preserve multi-word denials such as "não se pode afirmar que".
    tokens = previous.rsplit(None, 8)
    tail = previous[len(tokens[0]):] if len(tokens) == 9 else previous
    prefix = tail + "\n" if previous else ""
    suffix = "\n" + following[:2 * max(len(query), len(excerpt)) + 160] if following else ""
    window = prefix + current + suffix
    start, end = len(prefix), len(prefix) + len(current)
    # Reapply the same context rule when moving from the index to the PDF.
    # A nearby question or conditional may contain the same literal words.
    if accept:
        span = exact_span(query, window, accept=lambda text, s: s[1] > start and accept(text, s))
        if not span:
            return None
        match = Comparison(exact_span=span)
    else:
        match = compare(query, window)
    # A short phrase in the look-behind is not itself a hit on this page.
    while match.exact_span and match.exact_span[1] <= start:
        cut = match.exact_span[1]
        window = window[cut:]
        start, end = start - cut, end - cut
        match = compare(query, window)
    span = match.exact_span
    conflict = None
    if match.conflict and match.evidence_span:
        if _relevant(query, window[slice(*match.evidence_span)]):
            conflict, span = match.conflict, match.evidence_span
    if not span and excerpt:
        span = exact_span(excerpt, window)
    if not span or span[0] >= end or span[1] <= start:
        return None
    page = number - 1 if span[0] < start else number
    # Keep the text around a match contiguous, including across a page break.
    before = previous + "\n" if previous and span[0] - start < 240 else ""
    after = "\n" + following if following and end - span[1] < 240 else ""
    offset = len(before) - start
    position = span[0] - start if page == number else span[0] + offset
    return LocatedPassage(
        page, before + current + after, (span[0] + offset, span[1] + offset),
        _section(toc, pages, page, position), conflict, match.exact_span is not None,
    )


def locate_passage(
    path: str, query: str, excerpt: str, page_hint: int | None, *, allow_full_scan: bool = False,
    accept: SpanFilter | None = None,
) -> LocatedPassage | None:
    """Prefer the query, then an actual discrepancy, then the returned excerpt."""
    if not path or not (query or excerpt):
        return None
    hint = page_hint if page_hint and page_hint > 0 else None
    if hint is None and not allow_full_scan:
        return None
    try:
        stat = os.stat(path)
        key = (path, stat.st_mtime_ns, stat.st_size)
        first, last = (max(1, hint - _RADIUS), hint + _RADIUS) if hint else (1, _BATCH)
        count, toc, pages = _window(*key, first, last)
        best = None
        while True:
            numbers = range(first, min(last, count) + 1)
            for number in sorted(numbers, key=lambda n: abs(n - (hint or 1))):
                found = _on_page(pages, toc, number, query, excerpt, accept)
                if not found or not first <= found.page <= last:
                    continue
                if found.exact:
                    return found
                if best is None or (found.conflict and not best.conflict):
                    best = found
            if hint:
                if best or not allow_full_scan:
                    return best
                hint, first = None, 1
            else:
                first = last + 1
            if first > count:
                return best
            last = first + _BATCH - 1
            _, toc, pages = _window(*key, first, last)
    except (OSError, ValueError, RuntimeError):
        logging.getLogger(__name__).warning("Could not locate citation in local PDF", exc_info=True)
        return None
