"""Keep each commentator's evidence separate in the Catena Aurea."""

import pytest
import test_verification_regressions as examples
from services import verification_service as vf


HOST = "Santo Tomás de Aquino"
GOLDEN = "São João Crisóstomo"
AUG = examples.AUGUSTINE
LOVE = "Grande é o amor e mais forte que o fogo"
HOPE = "Ele controla a sua ousadia, mas não destrói a sua esperança"
PAGE = (
    "João 13: 36–38 SÃO JOÃO CRISÓSTOMO: (Hom. lxxiii. 3) " + LOVE + "; nada pode impedir seu curso. "
    "SANTO AGOSTINHO: (Tr. lxvi. 1) O discípulo pergunta isso. Jesus respondeu-lhe: "
    "Para onde eu vou, não podes seguir-me agora; " + HOPE + "; não, confirma isso. "
    "SÃO BEDA: A qual há de ser a resposta?"
)


@pytest.fixture
def verify():
    harness = examples.VerificationRegressions()
    harness.setUp()

    def check(quote, author=AUG, text=PAGE, section="", catena=True, language="pt"):
        hits = harness.source(HOST if catena else author, text, page=421)
        with harness.session.begin() as db:
            chunk = db.get(vf.Chunk, hits[0].chunk_id)
            chunk.chapter_or_section = section
            if catena:
                db.get(vf.Book, chunk.book_id).title = "Catena Aurea Vol 4 Evangelho de São João"
        harness.service.text_search.search.return_value = hits
        return harness.service.verify(vf.VerifyCitationRequest(quote=quote, attributed_to=author, language=language))

    try:
        yield check
    finally:
        harness.doCleanups()


@pytest.mark.parametrize("quote,speaker,other", [(LOVE, GOLDEN, AUG), (HOPE, AUG, GOLDEN)])
def test_credits_are_bounded_by_the_commentary_heading(verify, quote, speaker, other):
    for requested in (speaker, other, HOST):
        result = verify(quote, requested)
        assert result.status_code == ("CITADA_POR_OUTRO_AUTOR" if requested == speaker
                                      else "CITADA_EM_TEXTO_SECUNDARIO")
        assert result.author is None and not result.reference.is_primary_source
        assert result.reference.pdf_page == 421
        assert result.matched_excerpt == quote
        assert speaker.split()[-1] in result.explanation
        surroundings = (result.context_before or "") + (result.context_after or "")
        assert other.upper() not in surroundings and "BEDA" not in surroundings
        assert (LOVE if quote == HOPE else HOPE) not in surroundings


@pytest.mark.parametrize("boundary", [
    "GLOSA:", "SÃO BEDA:", "João 13: 36–38", "São Jerônimo:", "João 13, 36:",
])
def test_unknown_or_biblical_headings_end_the_previous_credit(verify, boundary):
    text = "SANTO AGOSTINHO: Uma passagem anterior. " + boundary + " " + HOPE
    result = verify(HOPE, text=text)
    assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
    assert not result.author and "Agostinho" not in result.explanation
    assert "passagem anterior" not in (result.context_before or "")


def test_mixed_case_commentator_carries_its_own_credit(verify):
    result = verify(HOPE, text=PAGE.replace("SANTO AGOSTINHO:", "Santo Agostinho:"))
    assert result.status_code == "CITADA_POR_OUTRO_AUTOR"
    assert "Agostinho" in result.explanation and LOVE not in result.context_before


def test_no_unqualified_credit_for_embedded_speech_or_an_editors_note(verify):
    for result in (verify("Para onde eu vou, não podes seguir-me agora"), verify(HOPE, section="Notas"),
                   verify(HOPE, text=HOPE, author=HOST)):
        assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
        assert not result.author and not result.reference.is_primary_source


def test_catena_preserves_negation_and_does_not_join_two_voices(verify):
    edited = verify(HOPE.replace("não ", ""))
    assert edited.status_code == "TEXTO_DIVERGENTE"
    assert "não" in edited.matched_excerpt and not edited.author
    assert "CRISÓSTOMO" not in (edited.context_before or "")
    for wording in ("O amor não destrói a esperança", "Destrói a esperança"):
        result = verify(wording)
        assert result.status_code == "NAO_ENCONTRADA"
        assert not result.author and not result.reference and not result.matched_excerpt
        assert "não destrói a sua esperança" in result.explanation
        assert "Agostinho" in result.explanation and "421" in result.explanation
        assert "sujeito" in result.explanation
        related = result.related_passage
        assert related.kind == "context" and related.pdf_page == 421
        assert related.work == "Catena Aurea Vol 4 Evangelho de São João"
        assert related.excerpt == "não destrói a sua esperança"
    mixed = verify("nada pode impedir seu curso Santo Agostinho Tr lxvi 1 O discípulo pergunta isso")
    assert mixed.status_code == "NAO_ENCONTRADA"


def test_context_hint_requires_a_credited_passage_and_the_complete_negation(verify):
    for text in (HOPE, PAGE.replace("não destrói", "destrói"), PAGE.replace("sua esperança", "sua alma")):
        result = verify("Destrói a esperança", text=text)
        assert "421" not in result.explanation and result.status_code == "NAO_ENCONTRADA"
        assert result.related_passage is None


@pytest.mark.parametrize("query", [
    "O amor nao destroi a esperanca", "Destroi a esperanca", "O amor não destroi a esperança",
])
def test_accentless_commentary_shows_the_actual_printed_words(verify, query):
    for language in (None, "pt"):
        result = verify(query, language=language)
        assert result.status_code == "NAO_ENCONTRADA"
        assert not result.reference and not result.author
        assert result.related_passage.excerpt == "não destrói a sua esperança"
        assert result.related_passage.pdf_page == 421
    assert verify(query, language="es").related_passage is None
    assert verify(query, text=PAGE.replace("não destrói", "destrói")).related_passage is None


def test_short_clause_is_not_a_free_standing_assertion(verify):
    result = verify("não destrói a sua esperança")
    assert result.status_code == "CITADA_POR_OUTRO_AUTOR"
    assert "sujeito" in result.explanation and "Ele controla" in result.context_before
    assert "SÃO JOÃO" not in result.context_before


def test_short_literal_fragment_retains_its_subject_and_warns_against_reassignment(verify):
    result = verify("Destrói a esperança", text="O desespero destrói a esperança.", catena=False)
    assert result.status_code == "CONFIRMADA_EXATA"
    assert result.context_before == "O desespero"
    assert "sujeito" in result.explanation
    assert verify("Destrói a esperança", text="O amor não destrói a esperança.", catena=False).status_code == "TEXTO_DIVERGENTE"
