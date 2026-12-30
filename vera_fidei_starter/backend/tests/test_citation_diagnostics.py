"""Diagnostics must not promote an unsupported extension into a quotation."""

import pytest
import test_verification_regressions as examples
from services import verification_service as vf


@pytest.fixture
def case():
    harness = examples.VerificationRegressions()
    harness.setUp()
    try:
        yield harness
    finally:
        harness.doCleanups()


@pytest.mark.parametrize("verb", ["faz", "faze"])
def test_editorial_parallel_is_only_a_diagnostic(case, verb):
    quote = f"Ama e {verb} o que quiseres com o dinheiro dos outros"
    hits = case.source(examples.AUGUSTINE, "59 Expressão semelhante à conhecida “Ama e faze o que quiseres”.", page=68)
    result = case.verify(examples.AUGUSTINE, quote, hits)
    assert result.status_code == "NAO_ENCONTRADA"
    assert not result.author and not result.reference and not result.matched_excerpt
    assert "Ama e faze o que quiseres" in result.explanation
    assert "com o dinheiro dos outros" in result.explanation
    assert "secundário" in result.explanation and "68" in result.explanation
    assert result.related_passage.kind == "partial"
    assert result.related_passage.excerpt == "Ama e faze o que quiseres"


def test_related_page_is_independent_of_the_unconfirmed_attribution(case):
    quote = "Ama e faz o que quiseres com o dinheiro dos outros"
    hits = case.source(examples.AUGUSTINE, "59 Expressão semelhante à conhecida “Ama e faze o que quiseres”.", page=68)
    with case.session.begin() as db:
        chunk = db.get(vf.Chunk, hits[0].chunk_id)
        db.add(vf.BookFile(id=3990, book_id=chunk.book_id, original_filename="nota.pdf", stored_path="nota.pdf"))
        chunk.book_file_id = 3990
    result = case.verify(examples.AUGUSTINE, quote, hits)
    assert result.status_code == "NAO_ENCONTRADA"
    assert not any((result.reference, result.matched_excerpt, result.author, result.work))
    data = result.model_dump(mode="json")["related_passage"]
    assert data == dict(kind="partial", work="Obra", excerpt="Ama e faze o que quiseres",
                        pdf_file_id=3990, pdf_page=68)
    assert case.verify(examples.AUGUSTINE, "Ama e faze o que quiseres", hits).related_passage is None


def test_related_passage_obeys_the_same_plan_as_an_exact_reference(case):
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path
    from unittest.mock import patch

    route = Path(__file__).resolve().parents[1] / "api" / "routes" / "citations.py"
    spec = spec_from_file_location("related_passage_route", route)
    module = module_from_spec(spec)
    with patch.object(vf, "VerificationService", return_value=case.service):
        spec.loader.exec_module(module)
    hits = case.source(examples.AUGUSTINE, "Ama e faze o que quiseres.", page=68)
    result = case.verify(examples.AUGUSTINE, "Ama e faze o que quiseres com o dinheiro dos outros", hits)
    assert module._gate_result_for_plan(result, "fiel").related_passage is None
    assert module._gate_result_for_plan(result, "catequista").related_passage.pdf_page == 68


@pytest.mark.parametrize("verb", ["faz", "faze"])
@pytest.mark.parametrize("page,lead,maxim,citation", [
    (68, "59 Expressão semelhante, e anterior, à mais conhecida: “",
     "Ama e faze o que quiseres", "” de In Iohannis euangelium tractatus 7,8. 60 Ou o amor que procede da fé."),
    (114, "O que resulta na tão citada máxima agostiniana: “",
     "Ama e faze o que queres", "” (Io. ep. tr. 7,8). Assim sendo, o problema da moralidade..."),
])
def test_editorial_reference_after_closing_quotes_keeps_the_partial_diagnostic(
        case, verb, page, lead, maxim, citation):
    hits = case.source(examples.AUGUSTINE, lead + maxim + citation, page=page)
    if page == 114:
        with case.session.begin() as db:
            db.get(vf.Chunk, hits[0].chunk_id).chapter_or_section = "Notas"
    for tail in ("com o dinheiro dos outros", "mesmo que isso prejudique o próximo"):
        result = case.verify(examples.AUGUSTINE, f"Ama e {verb} o que quiseres {tail}", hits)
        assert result.status_code == "NAO_ENCONTRADA"
        assert not result.author and not result.reference and not result.matched_excerpt
        assert maxim in result.explanation and tail in result.explanation
        assert "secundário" in result.explanation and str(page) in result.explanation


@pytest.mark.parametrize("after", [
    "” (Io. ep. tr. 7,8), se não fizeres mal ao próximo.",
    "” (Io. ep. tr. 7,8)?", "” (Io. ep. tr. 7,8)...",
    "” de qualquer jeito.", "” (mas somente se houver caridade).",
    " (Io. ep. tr. 7,8).", "” (Io. ep. tr. 7,8) não consta da fonte.",
])
def test_bibliographic_hint_does_not_cut_qualifiers_or_open_quotes(case, after):
    text = '59 Expressão semelhante à conhecida “Ama e faze o que quiseres' + after
    hits = case.source(examples.AUGUSTINE, text, page=68)
    result = case.verify(examples.AUGUSTINE, "Ama e faze o que quiseres com o dinheiro dos outros", hits)
    assert result.status_code == "NAO_ENCONTRADA"
    assert "dinheiro" not in result.explanation


def test_an_unrelated_query_cannot_inherit_a_known_maxim(case):
    quote = "Ama e faz o que quiseres com o dinheiro dos outros"
    hits = case.source(examples.AUGUSTINE, "Ama com todo teu coração.")
    result = case.verify(examples.AUGUSTINE, quote, hits)
    assert "dinheiro" not in result.explanation and not result.reference


def test_independent_prefix_requires_a_sentence_boundary(case):
    quote = "A caridade transforma o coração e ilumina toda a cidade"
    prefix = "A caridade transforma o coração e ilumina"
    hits = case.source(examples.AUGUSTINE, prefix + ".")
    result = case.verify(examples.AUGUSTINE, quote, hits)
    assert result.status_code == "NAO_ENCONTRADA" and prefix in result.explanation
    assert "toda a cidade" in result.explanation and result.author is None
    hits = case.source(examples.AUGUSTINE, prefix + " o caminho da verdade.")
    assert "toda a cidade" not in case.verify(examples.AUGUSTINE, quote, hits).explanation


def test_short_fragment_requests_context_without_claiming_absence(case):
    result = case.verify(examples.AUGUSTINE, "Destrói a esperança", [])
    assert result.status_code == "NAO_ENCONTRADA"
    assert "contexto" in result.explanation and "sujeito" in result.explanation
    assert not result.reference


def test_parallel_preserves_negation_across_pages(case):
    hits = case.source(examples.AUGUSTINE, "É possível ouvir, mas não se",
                       "pode amar o que não se conhece.", page=63)
    result = case.verify(examples.AUGUSTINE, "Podemos amar o que não conhecemos", hits)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.matched_excerpt == "não se pode amar o que não se conhece"
    assert result.reference.wording_match == "variant"
    assert result.reference.pdf_page == 63 and "negação" in result.explanation


@pytest.mark.parametrize("negative", ["não", "nao"])
def test_parallel_across_the_two_indexed_pages_keeps_the_second_object(case, negative):
    hits = case.source(examples.AUGUSTINE,
                       "Pode-se conhecer algo ou nele acreditar, contudo pode-se não amá-lo; mas não se",
                       "pode amar o que não se conhece ou aquilo em que não se crê. Os santos", page=63)
    case.service.text_search.search.side_effect = lambda q, **kw: (
        hits[1:] if q == "pode amar o que não se conhece" and kw["phrase_only"] else []
    )
    result = case.verify(examples.AUGUSTINE, f"Podemos amar o que {negative} conhecemos", hits)
    assert result.status_code == "TEXTO_DIVERGENTE"
    assert result.reference.pdf_page == 63
    assert result.matched_excerpt.startswith("não se pode amar")
    assert "ou aquilo em que não se crê" in result.context_after


def test_no_partial_diagnostic_from_raw_ocr_or_from_a_question(case):
    quote = "Ama e faz o que quiseres com o dinheiro dos outros"
    for text in ["Ama e faze o que quiseres?", "Ama e faze o que quiseres..."]:
        assert "dinheiro" not in case.verify(examples.AUGUSTINE, quote,
                                             case.source(examples.AUGUSTINE, text)).explanation
    hits = case.source(examples.AUGUSTINE, "Ama e faze o que quiseres.")
    with case.session.begin() as db:
        db.get(vf.Chunk, hits[0].chunk_id).source_fidelity = "unverified_ocr"
    result = case.verify(examples.AUGUSTINE, quote, hits)
    assert "dinheiro" not in result.explanation and result.related_passage is None


@pytest.mark.parametrize("text", [
    "Não se pode amar o que não se conhece?",
    "Não se pode amar o que não se conhece totalmente.",
    "Não se pode amar o que não se conhece. Mas podemos amar o que não conhecemos.",
])
def test_question_qualification_or_exact_occurrence_is_not_a_contradiction(case, text):
    result = case.verify(examples.AUGUSTINE, "Podemos amar o que não conhecemos",
                         case.source(examples.AUGUSTINE, text))
    assert result.status_code != "TEXTO_DIVERGENTE"


def test_precise_negation_diagnostic_uses_only_the_difference():
    assert "non" in vf._difference_detail("Habere jam potest Deum", "Habere jam non potest Deum", "negation")
    assert "não" in vf._difference_detail("A alma não é mortal", "A alma é mortal", "negation")
    assert "treze" in vf._difference_detail("O Senhor chamou treze amigos", "O Senhor chamou doze amigos", "number")
    assert "doze" in vf._difference_detail("O Senhor chamou treze amigos", "O Senhor chamou doze amigos", "number")
    detail = vf._difference_detail("Doente durante 13 anos, foi curada",
                                   "Doente durante 12 anos, foi curada e foi por isso que ele disse", "number")
    assert "12" in detail and "13" in detail


def test_a_word_inside_another_claim_does_not_support_a_partial_maxim(case):
    hits = case.source(examples.AUGUSTINE, "Quem sabe se é verdade que ama e faz o que quiseres?")
    result = case.verify(examples.AUGUSTINE, "Ama e faz o que quiseres com o dinheiro dos outros", hits)
    assert "dinheiro" not in result.explanation


def test_a_real_omission_does_not_identify_the_wrong_negator(case):
    text = vf._difference_detail("A vida e o amor", "Nem a vida e não o amor", "negation")
    assert "omite" not in text
