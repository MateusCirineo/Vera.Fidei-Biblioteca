"""Source-only navigation must never turn a note or an OCR hit into evidence."""
from dataclasses import replace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.routes import search
from models.database import Base, Book, BookFile, Chunk, VerifiedPassage
from search.text_search import AcervoSearchHit, TextSearchClient


QUERY = "Ama e faze o que quiseres"
NOTE = f"59 Expressão semelhante, e anterior, à mais conhecida: “{QUERY}” de In Iohannis euangelium tractatus 7,8."


@pytest.fixture
def source(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(search, "SessionLocal", session)
    with session.begin() as db:
        db.add(Book(id=10, title="Explicação das Cartas", author="Agostinho", language="pt", collection="PT"))
        db.add(BookFile(id=20, book_id=10, original_filename="livro.pdf", stored_path="livro.pdf"))
        db.add(Chunk(id=30, book_id=10, book_file_id=20, text=NOTE, pdf_page=68,
                     source_fidelity="source_text", chapter_or_section="Notas"))
    try:
        yield AcervoSearchHit(30, 1.0, NOTE, "Agostinho", "Explicação das Cartas",
                              book_id=10, book_file_id=20, pdf_page=68, chapter_or_section="Notas")
    finally:
        engine.dispose()


def locate(hit, query=QUERY):
    hits = search._filter_quotable_hits_preserving_verified(
        [hit], query, limit=5, include_source_occurrences=True, include_unverified_locators=True,
    )
    return search._enrich_with_db(hits, query=query, preexcerpted=True)


def test_long_excerpt_centers_the_whole_phrase_in_original_spelling():
    text = "Não percas a coragem. " * 80 + "Não destrói a sua esperança, pois ainda pode segui-lo."
    excerpt = search._query_centered_excerpt(text, "nao destroi a sua esperanca", 140)
    assert "Não destrói a sua esperança" in excerpt
    assert not search._literal_query_supported("Ele não destrói a esperançazinha", "destrói a esperança")


def test_note_is_a_link_without_words_or_attribution(source):
    result, = locate(source)
    assert result.match_type == "related" and result.content_role == "notes"
    assert (result.book_file_id, result.pdf_page) == (20, 68)
    assert not any((result.text, result.translation_text, result.author, result.chunk_author, result.matched_query))
    assert not locate(replace(source, text="Esta nota não contém a máxima procurada."))
    assert not locate(replace(source, chapter_or_section="Índice", text="Índice. " + NOTE))
    assert not locate(replace(source, book_file_id=77))
    assert not locate(replace(source, pdf_page=72))
    assert not locate(source, QUERY + " com o dinheiro dos outros")


def test_confirmed_words_do_not_cross_editions_or_upgrade_ocr(source):
    with search.SessionLocal.begin() as db:
        db.get(Chunk, 30).source_fidelity = "unverified_ocr"
        db.add(VerifiedPassage(book_id=10, book_file_id=21, pdf_page=68, text=NOTE, text_sha256="test"))
    assert search._hit_ids_supported_by_verified_passage([source], QUERY) == set()
    direct, = search._enrich_with_db([source], query=QUERY)
    assert direct.text == "" and direct.source_fidelity == "unverified_ocr"
    assert not locate(source)


def test_embedded_note_and_legacy_hit_resolve_only_to_the_current_pdf(source):
    legacy = replace(source, book_file_id=None)
    result, = locate(legacy)
    assert (result.match_type, result.book_file_id, result.pdf_page) == ("related", 20, 68)
    inline, = locate(replace(source, chapter_or_section="Capítulo 1"))
    assert inline.match_type == "related" and not inline.author and not inline.text
    assert not locate(replace(legacy, pdf_page=69))


def test_stale_words_do_not_locate_a_replaced_chunk(source):
    with search.SessionLocal.begin() as db:
        db.get(Chunk, 30).text = "Outra nota que já não contém as palavras buscadas."
    assert not locate(source)


def test_number_density_cannot_hide_an_inline_note_or_reopen_an_index(source, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(search, "assess_content", lambda *args, **kwargs: SimpleNamespace(role="toc"))
    inline, = locate(replace(source, chapter_or_section=None))
    assert inline.match_type == "related" and not inline.text
    assert not locate(replace(source, chapter_or_section="Índice"))
    assert not locate(replace(source, text=QUERY + " 1 2 3", chapter_or_section=None))


def test_old_text_only_page_is_rechecked_and_never_exposed_as_a_quote(source):
    from types import SimpleNamespace
    from unittest.mock import Mock
    client = Mock()
    words = "Ele controla a sua ousadia, mas não destrói a sua esperança. Mas tu me seguirás depois."
    query = "nao destroi a sua esperanca"
    with search.SessionLocal.begin() as db:
        chunk = db.get(Chunk, 30)
        chunk.text, chunk.source_fidelity = words, "unverified"
    hit = replace(source, text=words, chapter_or_section=None)
    client.search_acervo_page.return_value = SimpleNamespace(hits=[hit], total=1, consumed=1)
    def lookup(q):
        return search._legacy_page_links(client, q, "", "", [], 5)
    assert not lookup("esperanca")
    assert not client.search_acervo_page.called
    links = lookup(query)
    result, = search._enrich_with_db(links, query=query, require_source_verified=True)
    assert not result.text and not result.author and not result.matched_query
    assert result.source_fidelity == "unverified_ocr"
    assert (result.book_file_id, result.pdf_page) == (20, 68)
    assert not lookup(query + " amanhã")
    with search.SessionLocal.begin() as db:
        db.get(Chunk, 30).text = "O trecho foi substituído."
    assert not search._enrich_with_db(links, query=query, require_source_verified=True)


def test_nonquotable_index_flag_yields_only_a_page_for_a_long_exact_phrase(source):
    client = object.__new__(TextSearchClient)
    def filters(query):
        body = client._build_acervo_es_body(
            query, ["text"], "", "", 10, original_query=query, literal_candidates_only=True,
            source_fidelities=["source_text", "verified"], include_page_counts=True,
        )
        return body["query"]["bool"]["filter"]
    assert {"terms": {"source_fidelity": ["source_text", "verified"]}} in filters(QUERY)
    assert "is_quotable" not in str(filters(QUERY))
    assert "is_quotable" in str(filters("amor"))
    raw = {"_id": "30", "_score": 1.0, "_source": {**vars(source), "chapter_or_section": "",
           "text": "Uma reflexão sobre outra passagem que se aplica a este caso. " + QUERY + ".",
           "is_quotable": False}}
    parsed, = client._parse_acervo_response({"hits": {"hits": [raw]}})
    page, = locate(parsed)
    assert page.match_type == "related" and not page.text
    assert not locate(parsed, "Ama")
