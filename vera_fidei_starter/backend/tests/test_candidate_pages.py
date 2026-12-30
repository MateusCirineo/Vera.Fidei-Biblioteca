"""Exercise citation retrieval with a ranked index and an independent catalogue."""

from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models.database import Base, Book, BookFile, Chunk
from schemas.citation import VerifyCitationRequest
from scripts.check_citations_61 import LANGUAGE_QUERIES
from services import verification_service as vf


AUTHOR, GREEK = next((a, q) for key, a, q, _ in LANGUAGE_QUERIES if key == "G06")
REQUEST = VerifyCitationRequest(quote=GREEK, attributed_to=AUTHOR, language="grc")


@pytest.fixture
def catalogue(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(vf, "SessionLocal", session)
    monkeypatch.setattr(vf, "_locate", Mock(return_value=None))
    monkeypatch.setattr(vf, "_ALWAYS_RUN_SEMANTIC", False)
    monkeypatch.setattr(vf, "_ENABLE_PDF_PAGE_SCAN", False)
    service = object.__new__(vf.VerificationService)
    service.scorer = vf.CombinedScorer()
    service.classifier = vf.DeterministicClassifier()
    service.explainer = vf.ResultExplainer()
    service.text_search = object.__new__(vf.TextSearchClient)
    service.text_search.es = Mock()
    service.text_search.search_in_chunks = Mock(return_value=([], True))
    service.semantic_search = Mock()
    service.semantic_search.search.return_value = []
    service._reviewed_page_text = Mock(return_value=None)

    # Legacy hits need no page fields or reindex. Only catalogue text is evidence.
    hits = []

    def search(*, index, body):
        return {"hits": {"hits": hits[:body["size"]]}}

    service.text_search.es.search.side_effect = search

    def add(file_id, page, text, *, primary=True, language="latim/grego",
            section="", fidelity="source_text", book_id=None, author=AUTHOR, chunk_author=None):
        with session.begin() as db:
            book_id = book_id or file_id
            if not db.get(Book, book_id):
                db.add(Book(id=book_id, title="Edição", author=author, language=language,
                            is_primary_source=primary))
            if not db.get(BookFile, file_id):
                db.add(BookFile(id=file_id, book_id=book_id, original_filename="test.pdf",
                                stored_path="test.pdf"))
            chunk_id = len(hits) + 1
            db.add(Chunk(id=chunk_id, book_id=book_id, book_file_id=file_id, pdf_page=page,
                         sequence_index=chunk_id, text=text, chapter_or_section=section, chunk_author=chunk_author,
                         source_fidelity=fidelity))
            hits.append({"_source": {"chunk_id": chunk_id}, "_score": 100 - chunk_id})

    yield service, add
    engine.dispose()


@pytest.mark.parametrize("reviewed", [True, False])
def test_sixth_hit_on_original_page_can_compete_without_certifying_raw_ocr(catalogue, reviewed):
    service, add = catalogue
    add(1, 410, GREEK, primary=False, fidelity="unverified_ocr")
    add(1, 410, GREEK, primary=False, fidelity="unverified_ocr")
    add(2, 45, GREEK, section="Estudo introdutório")
    add(3, 3, "Outro trecho.")
    add(4, 4, "Outro trecho.")
    # Synthetic positive control. No claim that the real page has been reviewed.
    add(3249, 351, GREEK, fidelity="verified" if reviewed else "unverified_ocr")
    service._candidate = Mock(wraps=service._candidate)
    result = service.verify(REQUEST)
    if reviewed:
        assert result.status_code == "CONFIRMADA_EXATA"
        assert (result.reference.pdf_file_id, result.reference.pdf_page) == (3249, 351)
    else:
        assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
        assert result.reference.pdf_page == 45
    first = [call.args[3] for call in service._candidate.call_args_list[:5]]
    assert len({(chunk.book_file_id, chunk.pdf_page) for chunk in first}) == 5
    assert service._candidate.call_count == 5  # The two OCR hits share one transcription.
    service.text_search.es.search.assert_called_once()
    service.semantic_search.search.assert_not_called()


def test_primary_anthology_page_competes_with_five_distinct_editorial_pages(catalogue):
    service, add = catalogue
    for file_id in range(1, 6):
        add(file_id, 9, GREEK, section="Introdução", book_id=1)
    add(6, 9, GREEK, author="Vários Padres Gregos", chunk_author="Inácio de Antioquia")
    result = service.verify(REQUEST)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.reference.pdf_file_id == 6
    service.text_search.search_in_chunks.assert_not_called()


def test_unreviewed_greek_has_a_locator_warning_only(catalogue):
    service, add = catalogue
    # Never display the OCR line, even when six words are in the correct order.
    add(3249, 351, "CAMADA_OCULTA " + GREEK.replace("τοῦ ", "").replace("ἀλήθομαι", "ἀλήθωμαι"),
        book_id=1741, author="Vários Padres Gregos", fidelity="unverified_ocr")
    result = service.verify(REQUEST)
    assert result.status_code == "NAO_ENCONTRADA"
    assert not result.author and not result.reference and not result.matched_excerpt
    assert "OCR" in result.explanation and "351" in result.explanation
    assert "CAMADA_OCULTA" not in str(result)


def test_unrelated_unreviewed_page_is_not_a_locator(catalogue):
    service, add = catalogue
    add(3249, 351, "λόγος θεοῦ καὶ ἄρτος", fidelity="unverified_ocr")
    result = service.verify(REQUEST)
    assert "351" not in result.explanation and not result.reference


def test_other_fragment_of_a_page_is_still_examined(catalogue):
    service, add = catalogue
    add(1, 7, "Texto alheio.")
    for _ in range(6):
        add(1, 7, "Outro fragmento.")
    add(1, 7, GREEK)
    for i in range(2, 7):
        add(i, 8, "Texto alheio.")
    service._candidate = Mock(wraps=service._candidate)
    result = service.verify(REQUEST)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.reference.pdf_file_id == 1
    first = [call.args[3] for call in service._candidate.call_args_list[:6]]
    assert len({chunk.book_file_id for chunk in first}) == 6
    assert service._candidate.call_count <= 10


@pytest.mark.parametrize("partial", [{"timed_out": True}, {"_shards": {"failed": 1}}])
def test_partial_index_never_reports_a_missing_quote(catalogue, partial):
    service, _ = catalogue
    service.text_search.es.search.side_effect = None
    service.text_search.es.search.return_value = {**partial, "hits": {"hits": []}}
    result = service.verify(REQUEST)
    assert result.status_code == "BUSCA_INDISPONIVEL"
    assert not result.reference
    service.semantic_search.search.assert_not_called()
