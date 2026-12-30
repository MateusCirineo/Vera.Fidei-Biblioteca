from pathlib import Path

import pymupdf
import pytest

from services.citation_pages import locate_passage


def make_pdf(path, pages, toc=()):
    with pymupdf.open() as doc:
        for number, text in enumerate(pages, 1):
            page = doc.new_page()
            page.insert_text((50, 65), text)
            page.insert_text((290, 815), str(number))
        if toc:
            doc.set_toc(toc)
        doc.save(path)
    return str(path)


def evidence(passage):
    return " ".join(passage.text[slice(*passage.span)].split())


def test_new_language_section_supersedes_an_older_outline_entry(tmp_path):
    path = make_pdf(tmp_path / "bilingual.pdf", [
        "Fim da tradução.", "Texto Grego do Didaquê\nInício do original.",
        "Continuação do original.", "Nova divisão.",
    ], [[1, "Capítulo XVI", 1], [1, "Anexo", 4]])
    for n, query in [(2, "Início do original"), (3, "Continuação do original")]:
        hit = locate_passage(path, query, "", n)
        assert hit.toc == ("Texto Grego do Didaquê",)
    assert locate_passage(path, "Nova divisão", "", 4).toc == ("Anexo",)


def test_selects_the_query_ahead_of_a_closer_variant_and_records_its_section(tmp_path):
    quote = "Voltarei daqui a 13 dias"
    path = make_pdf(
        tmp_path / "pages.pdf",
        ["Voltarei daqui a 12 dias.", "Outro testemunho.", "Ele disse: " + quote + ". Depois."],
        [[1, "Cartas", 1], [2, "Introdução", 1], [2, "Carta II", 3]],
    )
    found = locate_passage(path, quote, "Outro testemunho", 1)
    assert found.page == 3 and found.exact and not found.conflict
    assert found.toc == ("Cartas", "Carta II")
    assert evidence(found) == quote
    assert found.text[found.span[1]:].startswith(". Depois.")


def test_bookmarks_below_the_passage_cannot_rename_the_previous_section(tmp_path):
    path = make_pdf(tmp_path / "two-sections.pdf", [
        "Parte primeira\nO início do argumento.",
        "Ainda pertence à primeira parte.\nParte segunda\nChegou a hora de partir.\n"
        "Parte terceira\nO novo capítulo trata do amor.",
    ], [[1, "Obra", 1], [2, "Parte primeira", 1], [2, "Parte segunda", 2],
        [2, "Parte terceira", 2]])
    for quote, title in [
        ("Ainda pertence à primeira parte", "Parte primeira"),
        ("Chegou a hora de partir", "Parte segunda"),
        ("O novo capítulo trata do amor", "Parte terceira"),
    ]:
        hit = locate_passage(path, quote, "", 2)
        assert hit.page == 2 and hit.toc == ("Obra", title)


def test_passage_spanning_pages_keeps_the_heading_at_its_first_word(tmp_path):
    path = make_pdf(tmp_path / "continuation.pdf", [
        "Parte primeira\nNa caridade encontramos", "a verdadeira paz.\nParte segunda\nOutra questão.",
    ], [[1, "Parte primeira", 1], [1, "Parte segunda", 2]])
    hit = locate_passage(path, "Na caridade encontramos a verdadeira paz", "", 2)
    assert hit.page == 1 and hit.toc == ("Parte primeira",)


def test_reference_to_a_heading_in_prose_does_not_move_the_bookmark(tmp_path):
    path = make_pdf(tmp_path / "inline.pdf", [
        "Parte primeira", "O texto já começou. Como veremos na Parte segunda, o tema é recorrente.",
    ], [[1, "Parte primeira", 1], [1, "Parte segunda", 2]])
    assert locate_passage(path, "O texto já começou", "", 2).toc == ("Parte segunda",)


@pytest.mark.parametrize("query, source, reason", [
    ("Mortal e poderoso", "Deus é imortal e poderoso.", "word_boundary"),
    ("Doente durante 13 anos", "Doente durante 12 anos.", "number"),
    ("13 anos", "Doente durante 12 anos.", "number"),
    ("Pode amar o que desconhece", "Não pode amar o que desconhece.", "negation"),
])
def test_finds_the_actual_disagreement_before_the_fallback_excerpt(tmp_path, query, source, reason):
    path = make_pdf(tmp_path / "conflict.pdf", ["Um trecho diferente.", source])
    found = locate_passage(path, query, "Um trecho diferente", 1)
    assert not found.exact and found.conflict == reason
    assert found.page == 2
    assert evidence(found).lower() in source.lower()
    assert evidence(found).lower() != query.lower()


def test_incidental_word_overlap_does_not_supplant_the_service_excerpt(tmp_path):
    excerpt = "O amor é paciente"
    path = make_pdf(tmp_path / "variant.pdf", ["Não ama a criatura desta espécie.", excerpt])
    found = locate_passage(path, "Deus ama toda criatura", excerpt, 1)
    assert not found.exact and not found.conflict
    assert found.page == 2 and evidence(found) == excerpt


def test_a_cross_page_quote_preserves_offsets_and_context(tmp_path):
    path = make_pdf(tmp_path / "break.pdf", [
        "Veja. O amor é paciente e benig-", "no no sofrimento. Depois vem a paz.",
    ])
    found = locate_passage(path, "O amor é paciente e benigno no sofrimento", "", 2)
    assert found.page == 1 and found.exact
    assert evidence(found) == "O amor é paciente e benig- no no sofrimento"
    assert found.text[:found.span[0]].strip().endswith("Veja.")
    assert found.text[found.span[1]:].startswith(". Depois")


def test_page_boundary_cannot_hide_a_negation(tmp_path):
    path = make_pdf(tmp_path / "negation.pdf", ["O autor insiste. Não", "tenhais medo das feras."])
    found = locate_passage(path, "Tenhais medo das feras", "", 2)
    assert not found.exact and found.conflict == "negation"
    assert found.page == 1
    assert evidence(found) == "Não tenhais medo das feras"


def test_source_offsets_survive_separate_text_lines_at_a_page_break(tmp_path):
    path = make_pdf(tmp_path / "offsets.pdf", ["O autor insiste. Não    se", "deve temer o mal."])
    found = locate_passage(path, "Deve temer o mal", "", 2)
    assert found.conflict == "negation"
    assert evidence(found) == "Não se deve temer o mal"


def test_search_is_scoped_to_the_hint_unless_explicitly_expanded(tmp_path):
    quote = "Caminhai na verdade e na justiça"
    path = make_pdf(tmp_path / "large.pdf", ["Paz."] * 4 + [quote])
    assert locate_passage(path, quote, "", 1) is None
    assert locate_passage(path, quote, "", 1, allow_full_scan=True).page == 5
    assert locate_passage(path, quote, "", None, allow_full_scan=True).page == 5


def test_variant_keeps_the_assertion_when_the_pdf_repeats_the_same_words(tmp_path):
    from services.citation_variants import assertion_context
    path = make_pdf(tmp_path / "repeated.pdf", [
        "Diz-se que a alma é imortal se isso se provar.",
        "A alma é imortal? Portanto, a alma é imortal: creia na verdade.",
    ])
    query = "a alma é imortal"
    found = locate_passage(path, query, query, 1, accept=assertion_context)
    assert found.page == 2 and found.exact
    assert found.text[:found.span[0]].endswith("Portanto, ")
    assert found.text[found.span[1]:].startswith(": creia")


def test_same_short_sentence_on_consecutive_pages_stays_on_the_hint(tmp_path):
    path = make_pdf(tmp_path / "repeat.pdf", ["Da paz de Deus.", "De Deus recebemos tudo."])
    found = locate_passage(path, "De Deus", "", 2)
    assert found.page == 2 and found.exact
    assert found.text[found.span[1]:].startswith(" recebemos")


def test_without_toc_an_editorial_heading_has_a_boundary(tmp_path):
    path = make_pdf(tmp_path / "intro.pdf", [
        "CLEMENTE ROMANO\nINTRODUÇÃO\nQuem era Clemente Romano?",
        "O editor comenta a linguagem deste livro.",
        "PRIMEIRA CARTA AOS CORÍNTIOS\nA Igreja vos saúda.",
    ])
    assert "INTRODUÇÃO" in locate_passage(path, "Quem era Clemente Romano", "", 1).toc
    assert "INTRODUÇÃO" in locate_passage(path, "O editor comenta", "", 2).toc
    assert "INTRODUÇÃO" not in locate_passage(path, "A Igreja vos saúda", "", 3).toc


def test_actual_pdf_hierarchy_does_not_leak_an_introduction_into_the_letter():
    folder = Path(__file__).resolve().parents[1] / "pdfs"
    path = str(next(folder.glob("9_*Vol._1*.pdf")))
    intro = locate_passage(path, "Não se trata de uma pergunta retórica", "", 12)
    assert intro.toc == ("CLEMENTE ROMANO", "INTRODUÇÃO")
    letter = locate_passage(path, "Cristo está entre os humildes", "", 25)
    assert letter.exact and "INTRODUÇÃO" not in letter.toc
    assert letter.toc[0] == "CLEMENTE ROMANO"


def test_replacing_the_pdf_at_the_same_path_invalidates_cached_text(tmp_path):
    path = tmp_path / "replace.pdf"
    make_pdf(path, ["Felizes os mansos."])
    assert locate_passage(str(path), "Felizes os mansos", "", 1).exact
    path.unlink()
    make_pdf(path, ["O coração paciente é manso."])
    assert locate_passage(str(path), "Felizes os mansos", "", 1) is None
    assert locate_passage(str(path), "O coração paciente é manso", "", 1).exact


def test_missing_or_invalid_pdf_cannot_supply_a_reference(tmp_path):
    path = tmp_path / "bad.pdf"
    assert locate_passage(str(path), "Uma frase", "", 1) is None
    path.write_bytes(b"bad")
    assert locate_passage(str(path), "Uma frase", "", 1) is None
