"""Portuguese copulas and conjunctions require different printed evidence."""

import unicodedata

import pytest

from services.citation_integrity import compare, exact_span, predicate_wording
from services.citation_variants import inversion_span, search_variants


@pytest.mark.parametrize("query,source", [
    ("Mortal e a alma", "Seu corpo mortal e a alma humana adquiriram a mais alta dignidade."),
    ("“Mortal e a alma”", "Seu corpo mortal e a alma humana."),
    ("Mortal e a alma?", "Seu corpo mortal e a alma humana."),
    ("Mortal é a alma", "Seu corpo mortal e a alma humana."),
    ("Imortal e a alma", "Seu espírito imortal e a alma humana."),
    ("A alma e mortal", "A alma e mortal memória são distintas."),
    ("Fiel e o Senhor", "O servo fiel e o Senhor caminham juntos."),
    ("Fiel e o Senhor", "Não julgue o servo fiel e o Senhor."),
    ("O homem é a imagem do próprio Deus", "O homem e a imagem do próprio Deus caminham juntos."),
])
def test_conjunction_never_supports_a_predicate_or_its_negation(query, source):
    result = compare(query, source)
    assert not result.exact_span and not result.conflict and not result.evidence_span
    assert exact_span(query, source) is None


def test_later_real_predicate_supersedes_the_conjunction_and_preserves_offsets():
    printed = unicodedata.normalize("NFD", "MORTAL É A ALMA")
    source = "O corpo mortal e a alma humana. " + printed + "."
    span = exact_span("mortal e a alma", source)
    assert span and source[slice(*span)] == printed
    assert compare("mortal e a alma", source).exact_span == span


@pytest.mark.parametrize("query,printed", [
    ("Mortal e a alma", "a alma é mortal"),
    ("Imortal e a alma", "a alma é imortal"),
    ("Fiel e o Senhor", "o senhor é fiel"),
    ("O Senhor e fiel", "fiel é o senhor"),
])
def test_inversion_requires_an_attested_accented_assertion(query, printed):
    assert printed in search_variants(query)
    source = f"Portanto, {printed}."
    span = inversion_span(query, source)
    assert span and source[slice(*span)] == printed
    assert inversion_span(query, printed.replace("é", "e") + ".") is None
    assert inversion_span(query, printed + "?") is None
    assert inversion_span(query, printed + " se isso se provar.") is None


@pytest.mark.parametrize("words", [
    "O homem e a mulher", "O justo e fiel", "O corpo mortal e a alma humana",
    "Mortal e poderoso", "A alma e o corpo", "Ama e faze o que quiseres",
])
def test_real_conjunctions_are_preserved_without_inverting_nouns(words):
    assert exact_span(words, words + ".") == (0, len(words))
    assert predicate_wording(words) is None
    assert not search_variants(words)


def test_unaccented_question_does_not_request_an_assertion_in_reverse():
    assert predicate_wording("Mortal e a alma?") is None
    assert not search_variants("Mortal e a alma?")
    assert predicate_wording("“Mortal e a alma”") == "mortal é a alma"


def test_conjunction_cannot_preempt_a_reported_opinion_in_another_book():
    import test_verification_regressions as examples
    from test_reported_opinion import AUGUSTINE

    case = examples.VerificationRegressions()
    case.setUp()
    try:
        wrong = case.source("Orígenes", "Seu corpo mortal e a alma humana.", page=140)
        report = case.source(examples.AUGUSTINE, AUGUSTINE, page=85)
        case.service.text_search.search.side_effect = lambda q, **kw: (
            report if kw["phrase_only"] and q == "a alma é mortal" else wrong
        )
        result = case.verify(examples.AUGUSTINE, "Mortal e a alma", wrong)
        assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
        assert result.reference.pdf_page == 85 and not result.reference.is_primary_source
        assert result.matched_excerpt == "a alma é mortal"
        assert not result.author and "Zenão" in result.explanation
    finally:
        case.doCleanups()
