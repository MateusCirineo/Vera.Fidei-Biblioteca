"""An OCR hit locates a page. Only its reviewed words can support a verdict."""

from hashlib import sha256
from unittest.mock import Mock

import pytest
import pymupdf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models.database import Base, Book, BookFile, Chunk, Translation, VerifiedPassage
from schemas.citation import VerifyCitationRequest
from scripts.check_citations_61 import LANGUAGE_QUERIES
from scripts.ocr_reindex_books import KNOWN_SOURCE_PASSAGES
from search.text_search import TextSearchHit
from services import verification_service as vf
from services.citation_pages import LocatedPassage


AUTHOR = "São Cipriano de Cartago"
G06 = next(text for key, _, text, _ in LANGUAGE_QUERIES if key == "G06")
GREEK_PRINTED = "Σῖτός εἰμι Θεοῦ, καὶ δι’ ὀδόντων θηρίων ἀλήθωμαι"
G01, G02 = (quote for key, _, quote, _ in LANGUAGE_QUERIES if key in {"G01", "G02"})
REVIEWED = KNOWN_SOURCE_PASSAGES[1777, 256][2]
RAW = "OCR ante. " + G01.replace("non", "nom", 1) + " OCR post."


@pytest.fixture
def catalog(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(vf, "SessionLocal", session)
    monkeypatch.setattr(vf, "_locate", Mock(return_value=None))
    service = object.__new__(vf.VerificationService)
    service.scorer = vf.CombinedScorer()
    service.classifier = vf.DeterministicClassifier()
    service.explainer = vf.ResultExplainer()
    service.text_search = Mock()
    service.semantic_search = Mock()
    service.semantic_search.search.return_value = []
    service._reviewed_page_text = Mock(return_value=None)

    def verify(quote, hit=1, language="la", author=AUTHOR):
        service.text_search.search.return_value = [TextSearchHit(chunk_id=hit, score=1.0, excerpt="")]
        return service.verify(VerifyCitationRequest(quote=quote, attributed_to=author, language=language))

    verify.reviewed_page = service._reviewed_page_text
    with session() as db:
        db.add(Book(id=1777, title="De unitate ecclesiae", author=AUTHOR, language="la",
                    collection="PL", is_primary_source=True))
        db.add(BookFile(id=3285, book_id=1777, original_filename="PL004.pdf", stored_path="PL004.pdf"))
        db.add(Chunk(id=1, book_id=1777, book_file_id=3285, pdf_page=256, sequence_index=1,
                     text=RAW, source_fidelity="unverified_ocr", extraction_method="ocr"))
        db.commit()
        yield db, verify
    engine.dispose()


def review(db, text=REVIEWED, *, book=1777, file=3285, page=256, method="visual_pdf"):
    db.add(VerifiedPassage(book_id=book, book_file_id=file, pdf_page=page, text=text, language="la",
                           text_sha256=sha256(text.encode()).hexdigest(), verification_method=method))
    db.commit()


def hidden_layer(text):
    return LocatedPassage(256, text, (0, len(text)), (), None, True)


@pytest.mark.parametrize("query,printed,catena", [
    ("O amor nao destroi a esperanca", "não destrói a sua esperança", True),
    ("Destroi a esperanca", "não destrói a sua esperança", True),
    ("Ama e faz o que quiseres com o dinheiro dos outros", "Ama e faze o que quiseres", False),
])
def test_visual_parallel_keeps_the_original_spelling_without_confirming_claim(catalog, query, printed, catena):
    db, verify = catalog
    import test_citation_context as context

    book = db.get(Book, 1777)
    book.title = "Catena Aurea Vol 4 Evangelho de São João" if catena else "Obra"
    book.author = context.HOST if catena else context.AUG
    book.language = "pt"
    page = context.PAGE if catena else f"59 Expressão semelhante à conhecida “{printed}” de In Iohannis euangelium tractatus 7,8."
    db.get(Chunk, 1).text = page
    review(db, page + " Outra edição.", file=9876)
    review(db, page + " OCR.", method="ocr")
    assert verify(query, author=context.AUG, language="pt").related_passage is None
    review(db, page)
    result = verify(query, author=context.AUG, language="pt")
    assert result.status_code == "NAO_ENCONTRADA"
    assert not (result.matched_excerpt or result.reference or result.author)
    assert result.related_passage.excerpt == printed
    assert result.related_passage.pdf_file_id == 3285
    assert result.related_passage.pdf_page == 256


@pytest.mark.parametrize(("quote", "status"), [(G01, "CONFIRMADA_EXATA"), (G02, "TEXTO_DIVERGENTE")])
def test_partial_transcription_controls_wording_context_and_page(catalog, quote, status):
    db, verify = catalog
    # The machine layer agrees with the altered claim, even though the scan does not.
    vf._locate.return_value = hidden_layer(G02)
    db.add(Translation(chunk_id=1, language="pt", text="Tradução do OCR sem revisão."))
    review(db, "Passagem alheia na mesma página.")
    review(db)
    result = verify(quote)
    assert result.status_code == status
    assert result.matched_excerpt == G01.rstrip(".")
    assert result.reference.pdf_page == 256 and result.reference.pdf_file_id == 3285
    assert result.context_before is None
    assert result.context_after == REVIEWED[len(result.matched_excerpt):]
    assert result.matched_translation is None
    if quote == G02:
        assert "negação" in result.explanation


def test_comparison_does_not_require_the_raw_ocr_to_preserve_the_words(catalog):
    db, verify = catalog
    db.get(Chunk, 1).text = "litterae corruptae"
    review(db)
    assert verify(G02).status_code == "TEXTO_DIVERGENTE"
    assert verify(G01).status_code == "CONFIRMADA_EXATA"
    verify.reviewed_page.assert_not_called()


def test_pg005_visual_reading_and_two_differences_are_independent_of_ocr(catalog):
    db, verify = catalog
    name, digest, fragment = vf._VISUAL_FRAGMENTS[1741, 3249, 351]
    assert name == "PG005.pdf" and len(digest) == 64
    assert fragment == GREEK_PRINTED
    db.get(Chunk, 1).text = G06
    verify.reviewed_page.return_value = fragment
    result = verify(G06, language="grc")
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.matched_excerpt == GREEK_PRINTED and not result.matched_translation
    assert all(word in result.explanation for word in ("τοῦ", "ἀλήθομαι", "ἀλήθωμαι"))
    assert verify(GREEK_PRINTED, language="grc").status_code == "CONFIRMADA_EXATA"
    for query in (G06.replace(" τοῦ", ""), G06.replace("ἀλήθομαι", "ἀλήθωμαι")):
        assert verify(query, language="grc").status_code == "TEXTO_DIVERGENTE"


@pytest.mark.parametrize("phrase", [
    G06 + " καὶ ἄλλο", G06.replace("θηρίων", "ἀνθρώπων"), G06.replace("τοῦ", "οὐ"),
    G06.replace("καὶ", "καὶ οὐ"), "σῖτός εἰμι τοῦ θεοῦ",
])
def test_reviewed_greek_does_not_support_new_clauses_or_unrelated_words(phrase):
    assert vf._reviewed_comparison(phrase, [vf.VerifiedPassageCandidate(GREEK_PRINTED)]) is None


def test_hash_checked_fallback_must_also_support_the_comparison(catalog):
    db, verify = catalog
    review(db, "Passagem alheia na mesma página.")
    verify.reviewed_page.return_value = REVIEWED
    assert verify(G02).status_code == "TEXTO_DIVERGENTE"
    assert verify(G01).status_code == "CONFIRMADA_EXATA"
    assert verify(G01.replace(",", "")).status_code == "NAO_ENCONTRADA"


def test_packaged_fragment_is_bound_to_visual_pixels_and_source(catalog, tmp_path, monkeypatch):
    db, _ = catalog
    source = tmp_path / "PL004.pdf"
    with pymupdf.open() as document:
        document.new_page().insert_text((33, 72), G01)
        document.save(source)
    with pymupdf.open(source) as document:
        digest = sha256(document[0].get_pixmap().samples).hexdigest()
    chunk = db.get(Chunk, 1)
    chunk.pdf_page = 1
    chunk.source_file.stored_path = str(source)
    service = object.__new__(vf.VerificationService)
    storage = Mock()
    storage.resolve_local_path.return_value = str(source)
    monkeypatch.setattr(vf, "get_pdf_storage", lambda: storage)
    monkeypatch.setattr(vf, "_VISUAL_FRAGMENTS", {(1777, 3285, 1): ("PL004.pdf", digest, G01)})
    assert service._reviewed_page_text(chunk, G02) == G01
    assert service._reviewed_page_text(chunk, "Aurea mediocritas") is None
    chunk.pdf_page = 2
    assert service._reviewed_page_text(chunk, G01) is None
    chunk.pdf_page = 1
    chunk.source_file.original_filename = "other.pdf"
    assert service._reviewed_page_text(chunk, G01) is None
    chunk.source_file.original_filename = source.name
    with pymupdf.open() as document:
        document.new_page().insert_text((33, 72), G02)
        document.save(source)
    assert service._reviewed_page_text(chunk, G01) is None
    source.unlink()
    assert service._reviewed_page_text(chunk, G01) is None
    storage.resolve_for_processing.assert_not_called()


def test_registered_page_without_transcription_does_not_approve_an_ocr_hit(monkeypatch):
    row = Chunk(book_id=42, book_file_id=75, pdf_page=7, text=G01, source_fidelity="unverified_ocr")
    monkeypatch.setattr(vf, "_VISUAL_FRAGMENTS", {(42, 75, 7): ("page.pdf", "a" * 64, None)})
    assert vf.VerificationService._reviewed_page_text(row, G01) is None


@pytest.mark.parametrize("fidelity,method", [("unverified", "scanned_audited"), ("unverified", "ocr")])
def test_legacy_scan_cannot_use_its_text_layer(catalog, fidelity, method):
    db, verify = catalog
    row = db.get(Chunk, 1)
    row.source_fidelity, row.extraction_method = fidelity, method
    db.commit()
    vf._locate.return_value = hidden_layer(G02)
    assert verify(G02).status_code == "NAO_ENCONTRADA"


def test_fully_reviewed_page_is_not_overwritten_by_its_hidden_layer(catalog):
    db, verify = catalog
    row = db.get(Chunk, 1)
    row.source_fidelity, row.extraction_method, row.text = "verified", "visual_transcription", REVIEWED
    db.commit()
    vf._locate.return_value = hidden_layer(G02)
    assert verify(G02).status_code == "TEXTO_DIVERGENTE"


@pytest.mark.parametrize("different", [
    {"book": 1778}, {"file": 3286}, {"page": 257}, {"method": "pending_visual_pdf"},
])
def test_review_must_belong_to_the_same_physical_source(catalog, different):
    db, verify = catalog
    review(db, **different)
    for quote in (G01, G02):
        result = verify(quote)
        assert result.status_code == "NAO_ENCONTRADA"
        assert result.reference is None


@pytest.mark.parametrize("file", [None, 3286])
def test_matching_ids_are_insufficient_without_a_file_owned_by_the_book(catalog, file):
    db, verify = catalog
    db.get(Chunk, 1).book_file_id = file
    if file:
        db.add(BookFile(id=file, book_id=1778, original_filename="other.pdf", stored_path="other.pdf"))
    review(db, file=file)
    assert verify(G01).status_code == "NAO_ENCONTRADA"
    assert verify(G02).status_code == "NAO_ENCONTRADA"
    verify.reviewed_page.assert_not_called()


def test_two_occurrences_cannot_lend_each_other_literal_wording(catalog):
    db, verify = catalog
    review(db, G01.replace(",", "") + " " + REVIEWED)
    result = verify(G01)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.matched_excerpt == G01.rstrip(".")
    assert result.context_before == G01.replace(",", "")


def test_unreviewed_wording_is_not_supported_by_other_text_on_the_page(catalog):
    db, verify = catalog
    other = "Verbum caro factum est, et habitavit in nobis."
    db.get(Chunk, 1).text = REVIEWED + " " + other
    review(db)
    for quote in (other, other.replace("caro", "non caro")):
        vf._locate.return_value = hidden_layer(quote)
        assert verify(quote).status_code == "NAO_ENCONTRADA"


def test_review_does_not_confirm_normalized_or_loosely_related_text(catalog):
    db, verify = catalog
    review(db)
    for quote in (G01.replace(",", ""), G02.replace("Deum", "Deum et mundum")):
        assert verify(quote).status_code == "NAO_ENCONTRADA"


@pytest.mark.parametrize("language", ["la", "pt"])
def test_unreviewed_ocr_cannot_be_confirmed_by_a_window_or_translation(catalog, monkeypatch, language):
    db, verify = catalog
    translated = "Não pode ter Deus por Pai quem não tem a Igreja por Mãe"
    db.add(Translation(chunk_id=1, language="pt", text=translated))
    db.commit()
    monkeypatch.setattr(vf, "_chunk_window_text", Mock(return_value=G01))
    result = verify(G01 if language == "la" else translated, language=language)
    assert result.status_code == "NAO_ENCONTRADA"
    assert result.matched_excerpt is None and result.matched_translation is None


def test_neighbor_hit_cannot_promote_raw_pdf_text_or_publish_ocr_context(catalog):
    db, verify = catalog
    clean = "Unus Deus et Pater omnium."
    db.add(Chunk(id=2, book_id=1777, book_file_id=3285, pdf_page=255, sequence_index=0,
                 text=clean, source_fidelity="source_text"))
    db.commit()
    vf._locate.return_value = hidden_layer(G02)
    assert verify(G02, hit=2).status_code == "NAO_ENCONTRADA"
    vf._locate.return_value = None
    result = verify(clean, hit=2)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert "OCR" not in (result.context_after or "")


def test_native_lookup_cannot_move_a_digital_excerpt_to_a_scanned_page(catalog):
    db, verify = catalog
    db.add(Chunk(id=2, book_id=1777, book_file_id=3285, pdf_page=255, sequence_index=0,
                 text=G01, source_fidelity="source_text"))
    db.commit()
    vf._locate.return_value = hidden_layer(G02)
    result = verify(G02, hit=2)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.reference.pdf_page == 255
    assert result.matched_excerpt == G01.rstrip(".")
