"""A quotation must be continuous, attributable and traceable to a source."""

import pytest
import test_verification_regressions as examples

from services import verification_service as vf


WRITER = examples.AUGUSTINE
CLAIM = "A concórdia entre os irmãos é uma virtude"
BEGIN, END = "Considerai com reverência", "os ensinamentos do mestre"


@pytest.fixture
def case():
    harness = examples.VerificationRegressions()
    harness.setUp()
    try:
        yield harness
    finally:
        harness.doCleanups()


@pytest.mark.parametrize("column,value", [
    ("sequence_index", 5), ("pdf_page", 99), ("pdf_page", 5),
    ("chunk_author", examples.CYPRIAN), ("chapter_or_section", "Notas"),
])
def test_separate_fragments_cannot_manufacture_a_quote(case, column, value):
    hits = case.source(WRITER, BEGIN, END + ".", page=10)
    with case.session.begin() as db:
        setattr(db.get(vf.Chunk, hits[1].chunk_id), column, value)
    result = case.verify(WRITER, BEGIN + " " + END, hits)
    case.assert_unsupported(result)
    assert result.matched_excerpt is None


def test_neighbor_credit_does_not_leak_into_valid_context(case):
    hits = case.source(WRITER, "Segundo Santo Ambrósio: “", CLAIM + ".", page=10)
    with case.session.begin() as db:
        db.get(vf.Chunk, hits[0].chunk_id).chunk_author = examples.CYPRIAN
    result = case.verify(WRITER, CLAIM, hits)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.context_before is None
    assert result.reference.pdf_page == 11


def test_adjacent_pages_can_still_form_a_continuous_passage(case):
    hits = case.source(WRITER, BEGIN, END + ".", page=10)
    result = case.verify(WRITER, BEGIN + " " + END, hits[1:])
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.reference.pdf_page == 10
    assert result.reference.text_basis == "source_text"
    assert result.reference.wording_match == "literal"


def test_a_whole_statement_in_a_disconnected_neighbor_can_stand_on_its_own(case):
    hits = case.source(WRITER, CLAIM + ".", "Matéria distinta e sem relação.", page=27)
    with case.session.begin() as db:
        db.get(vf.Chunk, hits[1].chunk_id).pdf_page = 29
    result = case.verify(WRITER, CLAIM, hits[1:])
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.reference.pdf_page == 27 and result.matched_excerpt == CLAIM
    assert "Matéria distinta" not in (result.context_after or "")


def test_detached_passage_keeps_its_own_negation_and_byline(case):
    hits = case.source(WRITER, "É falso dizer que", CLAIM.lower() + ".", "Outra página.", page=25)
    with case.session.begin() as db:
        db.get(vf.Chunk, hits[2].chunk_id).pdf_page = 29
        for hit in hits[:2]:
            db.get(vf.Chunk, hit.chunk_id).chunk_author = examples.CYPRIAN
    result = case.verify(WRITER, CLAIM, hits[2:])
    assert result.status_code == "TEXTO_DIVERGENTE" and result.author != WRITER
    assert result.matched_excerpt.startswith("É falso dizer que")
    assert result.reference.pdf_page == 25


@pytest.mark.parametrize("lead", ["Não é verdade que ", "É falso dizer que ", "É incorreto afirmar que "])
def test_express_denial_cannot_be_quoted_as_an_assertion(case, lead):
    hits = case.source(WRITER, lead + CLAIM.lower() + ".")
    result = case.verify(WRITER, CLAIM, hits)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.matched_excerpt.startswith(lead)
    assert result.reference.wording_match == "variant"


@pytest.mark.parametrize("lead", ["Disse Santo Ambrósio que ", "Afirmou Santo Ambrósio que "])
def test_indirect_speech_with_verb_before_name(case, lead):
    result = case.verify(WRITER, CLAIM, case.source(WRITER, lead + CLAIM.lower() + "."))
    assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
    assert not result.author and not result.reference.is_primary_source
    assert "Ambrósio" in result.explanation


def test_real_sentence_after_earlier_denial_keeps_its_credit(case):
    text = "É falso dizer que não há esperança. " + CLAIM + "."
    assert case.verify(WRITER, CLAIM, case.source(WRITER, text)).status_code == "CONFIRMADA_EXATA"


@pytest.mark.parametrize("negative,positive", [
    ("O Pai do universo, sendo ingênito, não tem nome imposto, pois todo aquele que tem nome supõe outro",
     "O Pai do universo, sendo ingênito, tem nome imposto, pois todo aquele que tem nome supõe outro"),
    ("O mestre ama a verdade e não ama o erro", "O mestre ama a verdade e ama o erro"),
    ("O mestre não ama o erro e ama a verdade", "O mestre ama o erro e não ama a verdade"),
    ("Qui non amat fratrem amat tenebras", "Qui amat fratrem amat tenebras"),
])
def test_each_repeated_predicate_keeps_its_own_negation(negative, positive):
    for query, reading in [(negative, positive), (positive, negative)]:
        assert vf.compare(query, "Assim, " + reading + ".").conflict == "negation"
        independent = vf.compare(query, reading + ". " + query + ".")
        assert independent.exact_span and not independent.conflict


def test_repetition_does_not_make_omitted_negation_a_paraphrase(case):
    text = ("O Pai do universo, sendo ingênito, não tem nome imposto, pois todo aquele que tem nome "
            "supõe outro mais antigo que o tenha imposto.")
    author = "São Justino Mártir"
    hit = case.source(author, "1" + text, page=67)
    result = case.verify(author, text.replace("não tem", "tem"), hit)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert "não tem nome imposto" in result.matched_excerpt
    assert "omite" in result.explanation and "negação" in result.explanation
    assert result.reference.pdf_page == 67
    assert case.verify(author, text, hit).status_code == "CONFIRMADA_EXATA"


def test_negative_synonyms_and_unrelated_repetitions_do_not_establish_a_reversal():
    query = "O mestre não ama o erro e ama a verdade"
    assert not vf.compare(query, query.replace("não", "nunca")).conflict
    assert not vf.compare(query, "O mestre não ama o erro e por isso ama a verdade.").conflict


@pytest.mark.parametrize("opening,closing", [('"', '"'), ("“", "”"), ("«", "»")])
def test_quoted_editorial_comment_keeps_secondary_status_on_a_conflict(case, opening, closing):
    lead = "Mas para Sto. Tomás, isso não tira ao sinal sua realidade própria: "
    hits = case.source(examples.THOMAS, lead + opening + examples.GRACE + closing + ".", page=37)
    for quote, expected in [(examples.GRACE, "CITADA_EM_TEXTO_SECUNDARIO"),
                            ("A graça destrói a natureza", "TEXTO_DIVERGENTE")]:
        result = case.verify(examples.THOMAS, quote, hits)
        assert result.status_code == expected
        assert result.reference.is_primary_source is False and not result.author
        assert result.reference.pdf_page == 37


def test_quotation_marks_alone_do_not_make_a_source_editorial(case):
    hits = case.source(examples.THOMAS, '“' + examples.GRACE + '”.')
    result = case.verify(examples.THOMAS, "A graça destrói a natureza", hits)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.reference.is_primary_source and result.author


@pytest.mark.parametrize("heading,number,primary", [
    ("Introdução", "1. ", True), ("Introdução do editor", "1. ", False), ("Introdução", "", False),
])
def test_an_authors_numbered_opening_is_distinct_from_an_editorial_introduction(case, heading, number, primary):
    title = "Primeiro livro a um amigo"
    text = f"{title}\n{heading}\n{number}Meu amigo, escuta. {CLAIM}."
    hits = case.source(WRITER, text)
    with case.session() as db:
        row = db.get(vf.Chunk, hits[0].chunk_id)
        toc = (WRITER, title, heading)
        assert vf._provenance(row.book, row, text, text.index(CLAIM), toc)[1] is primary
        assert vf._provenance(row.book, row, text, text.index(CLAIM), (WRITER, heading))[1] is False


@pytest.mark.parametrize("omitted", [False, True])
def test_misplaced_section_number_in_an_old_index_requires_the_pdf(case, tmp_path, omitted):
    from test_citation_pages import make_pdf

    # Text extracted by reading order put the following section number one line too early.
    sentence = "O Pai não tem nome imposto, pois todo aquele que tem nome supõe outro."
    pdf = tmp_path / "number.pdf"
    make_pdf(pdf, [sentence + " 2Pai e Senhor."])
    indexed = sentence.replace("que tem", "que 2 tem")
    hits = case.source(WRITER, indexed, pdf=pdf)
    with case.session.begin() as db:
        row = db.get(vf.Chunk, hits[0].chunk_id)
        row.source_fidelity = "verified"
        row.extraction_method = "legacy_audited"
    quote = sentence.replace("não tem", "tem") if omitted else sentence
    result = case.verify(WRITER, quote, hits)
    assert result.status_code == ("TEXTO_DIVERGENTE" if omitted else "CONFIRMADA_EXATA")
    assert result.reference.text_basis == "pdf_text"
    assert "não tem nome" in result.matched_excerpt and "que 2 tem" not in result.matched_excerpt
    if omitted:
        assert "negação" in result.explanation and "quantidade" not in result.explanation


def test_an_actual_quantity_in_a_legacy_index_is_never_deleted(case):
    quote = "No conselho havia muitas pessoas presentes"
    hits = case.source(WRITER, "No conselho havia 12 pessoas presentes.")
    with case.session.begin() as db:
        row = db.get(vf.Chunk, hits[0].chunk_id)
        row.source_fidelity = "verified"
        row.extraction_method = "legacy_audited"
    result = case.verify(WRITER, quote.replace("muitas", "13"), hits)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert "12" in result.matched_excerpt and "quantidade" in result.explanation.lower()


@pytest.mark.parametrize("quote,expected", [
    ("O mestre ensinou que não existe sabedoria sem amor", "CONFIRMADA_EXATA"),
    ("O mestre ensinou que existe sabedoria sem amor", "TEXTO_DIVERGENTE"),
])
def test_legacy_page_hint_does_not_override_the_actual_pdf_location(case, tmp_path, quote, expected):
    from test_citation_pages import make_pdf

    words = "O mestre ensinou que não existe sabedoria sem amor."
    path = tmp_path / "legacy.pdf"
    make_pdf(path, [
        "Primeira parte\nO mestre prosseguiu.", words + "\nPróximo título\nOutro assunto.",
    ], [[1, "Primeira parte", 1], [1, "Próximo título", 2]])
    hits = case.source(WRITER, words, pdf=path)
    with case.session.begin() as db:
        row = db.get(vf.Chunk, hits[0].chunk_id)
        row.source_fidelity = "verified"
        row.extraction_method = "legacy_audited"
    result = case.verify(WRITER, quote, hits)
    assert result.status_code == expected
    assert result.reference.pdf_page == 2 and result.reference.text_basis == "pdf_text"
    assert result.reference.chapter_or_section == "Primeira parte"


def test_normalized_match_preserves_the_edition_and_discloses_the_difference(case):
    plain = "A concordia entre os irmaos e uma virtude"
    result = case.verify(WRITER, plain, case.source(WRITER, CLAIM + "."))
    assert result.reference.wording_match == "normalized"
    assert result.matched_excerpt == CLAIM and "grafia" in result.explanation


def test_index_only_never_yields_a_verified_reference_or_excerpt(case):
    hits = case.source(WRITER, CLAIM + ".", page=33)
    with case.session.begin() as db:
        db.get(vf.Chunk, hits[0].chunk_id).source_fidelity = "unverified"
    result = case.verify(WRITER, CLAIM, hits)
    assert result.status_code == "REVISAO_NECESSARIA"
    assert result.reference.text_basis == "unverified_index"
    assert result.reference.pdf_page == 33 and not result.author and not result.matched_excerpt
    assert result.confidence != "Alta"


def test_weak_first_hit_cannot_outrank_a_verified_source(case):
    weak = case.source(WRITER, CLAIM + ".", page=33)
    strong = case.source(WRITER, CLAIM + ".", page=34)
    with case.session.begin() as db:
        db.get(vf.Chunk, weak[0].chunk_id).source_fidelity = "unverified"
    result = case.verify(WRITER, CLAIM, weak + strong)
    assert result.status_code == "CONFIRMADA_EXATA" and result.reference.pdf_page == 34


def test_translation_only_claim_cannot_certify_the_source_language(case):
    hits = case.source(WRITER, "Concordia inter fratres virtus est.", translation=CLAIM)
    result = case.verify(WRITER, CLAIM, hits)
    assert result.status_code == "TRADUCAO_FIEL"
    assert result.reference.wording_match == "translation"
    assert "tradução" in result.explanation and "original" in result.explanation
    assert result.confidence != "Alta"


def test_translation_with_an_extra_condition_is_not_a_literal_parallel(case):
    saved = "A concórdia entre os irmãos é uma virtude que merece louvor e atenção em todas as comunidades."
    altered = saved.replace("é uma", "às vezes é uma")
    assert vf._translation_fidelity(altered, saved) != "fiel"


def test_an_unverified_hit_does_not_end_the_search_for_supported_text(case):
    weak = case.source(WRITER, CLAIM + ".", page=33)
    strong = case.source(WRITER, CLAIM + ".", page=34)
    with case.session.begin() as db:
        db.get(vf.Chunk, weak[0].chunk_id).source_fidelity = "unverified"
    case.service.text_search.search.side_effect = lambda q, **kw: strong if kw["phrase_only"] else weak
    result = case.verify(WRITER, CLAIM, weak)
    assert result.status_code == "CONFIRMADA_EXATA" and result.reference.pdf_page == 34


def test_denial_at_end_of_previous_pdf_page_stays_attached(tmp_path):
    from test_citation_pages import make_pdf

    path = make_pdf(tmp_path / "denial.pdf", ["Antes de tudo, é falso dizer que", CLAIM.lower() + "."])
    hit = vf.locate_passage(path, CLAIM, "", 2)
    assert hit and hit.conflict == "negation" and not hit.exact and hit.page == 1


def test_automatic_language_is_reproducible_without_a_global_seed(monkeypatch):
    monkeypatch.setattr(vf.DetectorFactory, "seed", None)
    assert vf._language_factory().seed == 0
    assert len({vf._detect_language("A alma e mortal") for _ in range(10)}) == 1
    assert vf.DetectorFactory.seed is None
    assert vf._detect_language(CLAIM, "es") == "es"


@pytest.mark.parametrize("code,basis", [
    ("REVISAO_NECESSARIA", None), ("AUTORIA_DIVERGENTE", "unverified_index"), ("NAO_ENCONTRADA", None),
])
def test_academic_exports_reject_inconclusive_index_entries(code, basis):
    import json
    from types import SimpleNamespace
    from unittest.mock import patch
    from fastapi import HTTPException

    with patch.object(vf, "VerificationService"):
        from api.routes import citations
    entry = SimpleNamespace(user_id=1, status_code=code, reference_json=json.dumps({"text_basis": basis}),
                            author=None, work=None)
    with patch.object(citations, "SessionLocal") as session:
        session.return_value.__enter__.return_value.get.return_value = entry
        with pytest.raises(HTTPException) as error:
            citations.export_academic_ref(1, "bibtex", SimpleNamespace(id=1))
        assert error.value.status_code == 409
        entry.status_code = "CONFIRMADA_EXATA"
        entry.reference_json = "{}"  # Historical references have no text_basis.
        assert citations.export_academic_ref(1, "bibtex", SimpleNamespace(id=1)).status_code == 200
