"""Editorial sections must stay tied to a particular PDF and physical page."""
import hashlib
import json
from pathlib import Path

import pymupdf
import pytest

from ingestion.chunker import Chunker
from ingestion.pdf_extractor import PDFExtractor
from search.content_quality import assess_content


def make_pdf(path, texts, outline=()):
    with pymupdf.open() as doc:
        for text in texts:
            page = doc.new_page()
            page.insert_text((35, 60), text, fontsize=10)
        if outline:
            doc.set_toc(outline)
        doc.save(path)
    return str(path)


BODY = "Este parágrafo contém material suficiente para a leitura de toda a página desta edição."


def test_digital_ingestion_applies_the_outline_until_a_sibling_section(tmp_path):
    path = make_pdf(tmp_path / "obra.pdf", [BODY] * 5, [
        [1, "Autor", 1], [2, "Introdução", 1], [3, "A doutrina", 2],
        [2, "Primeira carta", 3], [2, "Notas explicativas", 4], [1, "Outro autor", 5],
    ])
    chunks = Chunker().chunk(PDFExtractor().extract(path), {})
    assert [c.get("chapter_or_section") for c in chunks] == ["Introdução", "Introdução", None, "Notas", None]
    for chunk in chunks:
        section = chunk.get("chapter_or_section")
        quality = assess_content(chunk["text"], section=section)
        assert quality.is_quotable == (section is None)
        assert chunk["source_fidelity"] == "source_text"


def test_all_chunks_of_a_page_keep_the_section_without_promoting_ocr():
    page = {"page_number": 6, "text": BODY * 80, "chapter_or_section": "Notas",
            "source_fidelity": "unverified_ocr"}
    chunks = Chunker().chunk([page, {"page_number": 7, "text": BODY}], {"chapter_or_section": "Carta"})
    assert len(chunks) > 2
    assert all(c["chapter_or_section"] == "Notas" and c["source_fidelity"] == "unverified_ocr"
               for c in chunks[:-1])
    assert chunks[-1]["chapter_or_section"] == "Carta"


def test_no_outline_requires_a_standalone_heading_and_stops_at_a_new_section(tmp_path):
    path = make_pdf(tmp_path / "sem_indice.pdf", [
        "POLICARPO DE ESMIRNA\nINTRODUÇÃO\n" + BODY, "continuação do comentário. " + BODY,
        "Primeira Carta aos Coríntios\n" + BODY, "A introdução da carta foi breve. " + BODY,
        "NOTAS\n" + BODY, "LIVRO SEGUNDO\n" + BODY, "ÍNDICE DE NOMES\n" + BODY,
    ])
    pages = PDFExtractor().extract(path)
    assert [p.get("chapter_or_section") for p in pages] == [
        "Introdução", "Introdução", None, None, "Notas", None, "Índice",
    ]


def test_mixed_page_and_bookmark_for_a_work_title_do_not_disqualify_the_whole_page(tmp_path):
    path = make_pdf(tmp_path / "misto.pdf", [
        "INTRODUÇÃO\n" + BODY + "\nPRIMEIRA CARTA\n" + BODY, BODY, BODY,
    ], [[1, "Introdução", 1], [1, "Primeira carta", 1], [1, "Introdução à vida devota", 2]])
    assert all(not p.get("chapter_or_section") for p in PDFExtractor().extract(path))


def test_real_volume_uses_pdf_pagination_and_does_not_tag_the_letters():
    from services.editorial_pages import mark_editorial_pages

    path = next((Path(__file__).resolve().parents[1] / "pdfs").glob("9_*Vol._1*.pdf"))
    with pymupdf.open(path) as doc:
        pages = [{"page_number": n, "text": doc[n - 1].get_text()}
                 for n in (4, 9, 12, 13, 14, 17, 19, 65, 79, 163, 183, 184)]
    mark_editorial_pages(pages, path)
    assert [p.get("chapter_or_section") for p in pages] == [
        "Índice", "Apresentação", "Introdução", "Introdução", "Introdução", "Introdução",
        None, None, "Introdução", "Introdução", None, None,
    ]


def test_unlisted_body_heading_stops_incomplete_outline(tmp_path):
    path = make_pdf(tmp_path / "sumario_parcial.pdf", [
        "INTRODUÇÃO\n" + BODY, BODY, "PRIMEIRA CARTA\n" + BODY, BODY,
    ], [[1, "Introdução", 1]])
    assert [p.get("chapter_or_section") for p in PDFExtractor().extract(path)] == [
        "Introdução", "Introdução", None, None,
    ]


def test_unlisted_notes_after_a_paragraph_do_not_disqualify_body_text(tmp_path):
    path = make_pdf(tmp_path / "nota_apos_carta.pdf", [BODY + "\nNOTAS\n" + BODY, BODY])
    assert all(not p.get("chapter_or_section") for p in PDFExtractor().extract(path))


def test_manifest_matches_one_edition_and_uses_one_based_inclusive_ranges(tmp_path, monkeypatch):
    path = tmp_path / "obra.pdf"
    make_pdf(path, [BODY] * 4)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = tmp_path / "ranges.json"
    manifest.write_text(json.dumps({digest: [[2, 3, "Notas"]]}), encoding="utf-8")
    monkeypatch.setenv("VF_EDITORIAL_RANGES_FILE", str(manifest))
    pages = PDFExtractor().extract(str(path))
    assert [p.get("chapter_or_section") for p in pages] == [None, "Notas", "Notas", None]
    other = tmp_path / "outra" / path.name
    other.parent.mkdir()
    make_pdf(other, [BODY + " Outra edição."] * 4)
    assert all(not p.get("chapter_or_section") for p in PDFExtractor().extract(str(other)))


@pytest.mark.parametrize("ranges", [
    [(1, 2, "Notas"), (2, 3, "Introdução")], [(0, 1, "Notas")],
    [(1, 4, "Notas")], [(3, 2, "Notas")], [(1, 1, "Carta")],
])
def test_invalid_or_conflicting_ranges_fail_before_marking_any_page(tmp_path, ranges):
    from services.editorial_pages import mark_editorial_pages

    path = make_pdf(tmp_path / "intervalo.pdf", [BODY] * 3)
    pages = [{"page_number": n, "text": BODY} for n in (1, 2, 3)]
    with pytest.raises(ValueError):
        mark_editorial_pages(pages, path, ranges=ranges)
    assert all("chapter_or_section" not in p for p in pages)
