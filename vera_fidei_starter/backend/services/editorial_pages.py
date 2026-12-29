"""Classify physical PDF pages during ingestion without changing their text or fidelity.

VF_EDITORIAL_RANGES_FILE optionally points to a reviewed JSON manifest. Keys are
lowercase SHA-256 digests of the PDF bytes, so different editions never share
annotations by filename. Values are inclusive, one-based ranges, for example
{"<digest>": [[1, 6, "Introdução"], [91, 96, "Notas"]]}. Only list whole pages.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

import pymupdf

from services.citation_integrity import normalize


_HEADINGS = {
    "introducao": "Introdução", "introducao geral": "Introdução",
    "apresentacao": "Apresentação", "prefacio": "Prefácio",
    "prologo do editor": "Prefácio", "estudo introdutorio": "Introdução",
    "notas": "Notas", "notas finais": "Notas", "notas explicativas": "Notas",
    "notas complementares": "Notas", "nota do editor": "Notas",
    "nota do tradutor": "Notas", "notas do editor": "Notas", "notas do tradutor": "Notas",
    "bibliografia": "Bibliografia", "referencias bibliograficas": "Bibliografia",
    "sumario": "Sumário", "indice": "Índice", "indice geral": "Índice",
    "indice de nomes": "Índice", "indice analitico": "Índice", "indice remissivo": "Índice",
}
_BODY = re.compile(
    r"^(?:(?:primeir[ao]|segund[ao]|terceir[ao]|[ivxlcdm]+|\d+) )?"
    r"(?:carta|epistola|livro|homilia|sermao|capitulo|tratado)\b"
)


def _label(title: str) -> str | None:
    # Avoid treating book titles such as "Introdução à vida devota" as an introduction.
    return _HEADINGS.get(re.sub(r"^(?:[ivxlcdm]+|\d+) ", "", normalize(title, keep_numbers=True)))


def _reviewed(path, count, ranges):
    registry = os.getenv("VF_EDITORIAL_RANGES_FILE")
    if registry:
        manifest = json.loads(Path(registry).read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict):
            raise ValueError("Expected a PDF digest to editorial ranges mapping")
        with open(path, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        ranges = [*ranges, *manifest.get(digest, [])]
    reviewed = {}
    for start, end, title in ranges:
        label = _label(title) if isinstance(title, str) else None
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= count or not label:
            raise ValueError(f"Invalid editorial range: {start!r}–{end!r} {title!r}")
        for number in range(start, end + 1):
            if number in reviewed:
                raise ValueError(f"Overlapping editorial ranges on PDF page {number}")
            reviewed[number] = label
    return reviewed


def _outline(toc, count):
    """A subheading inherits its parent until the next sibling or ancestor."""
    starts, mixed, stack = {}, set(), []
    for depth, title, number in sorted(toc, key=lambda row: row[2]):
        if not 1 <= number <= count:
            continue
        sibling = bool(stack and stack[-1][0] >= depth)
        while stack and stack[-1][0] >= depth:
            stack.pop()
        label = _label(title) or (stack[-1][1] if stack else None)
        if sibling and number in starts and bool(starts[number]) != bool(label):
            mixed.add(number)
        starts[number] = label
        stack.append((depth, label))
    return starts, mixed


def _body_heading(line: str) -> bool:
    # References to letters or books in the middle of a paragraph are not titles.
    return (len(line) <= 90 and line[0].isupper() and not re.search(r"[.,;?!]", line)
            and bool(_BODY.match(normalize(line))))


def mark_editorial_pages(pages: list[dict], pdf_path: str | Path, *, ranges=()) -> list[dict]:
    """Attach the section label persisted by the chunker and consumed by search."""
    try:
        with pymupdf.open(pdf_path) as doc:
            count, toc = len(doc), doc.get_toc()
    except (OSError, ValueError, RuntimeError):
        # A missing or unreadable outline must not discard independently extracted text.
        count, toc = max((p["page_number"] for p in pages), default=0), []
    reviewed = _reviewed(pdf_path, count, ranges)
    starts, mixed = _outline(toc, count)
    sections = iter(sorted(starts.items()))
    boundary = next(sections, None)
    current = fallback = None
    until = 0
    for page in sorted(pages, key=lambda p: p["page_number"]):
        number = page["page_number"]
        while boundary and boundary[0] <= number:
            current = boundary[1]
            fallback = None
            boundary = next(sections, None)
        lines = [t for s in (page.get("text") or "").splitlines() if (t := s.strip()) and not t.isdigit()]
        header = _label(lines[0]) if lines else None
        # An author heading may precede "Introdução". A paragraph followed by
        # "Notas", or a subheading inside an identified primary chapter, may not.
        if not header and len(lines) > 1 and lines[0].isupper() and (current or number not in starts):
            header = _label(lines[1])
            if header:
                lines = lines[1:]
        if header:
            fallback, until = header, number + 3
        elif lines and (_body_heading(lines[0]) or (len(lines[0]) > 4 and lines[0].isupper())):
            fallback = None
        label = current or (fallback if number <= until else None)
        if label and label not in {"Índice", "Sumário"} and any(_body_heading(line) for line in lines):
            label = current = fallback = None
        if number in mixed:
            label = fallback = None
        if number in reviewed:
            label = reviewed[number]
        if label:
            page["chapter_or_section"] = label
    return pages
