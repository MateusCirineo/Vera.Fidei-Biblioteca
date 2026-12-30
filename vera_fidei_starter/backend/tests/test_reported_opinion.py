"""A reported position is evidence about a person's views, not a verbatim credit."""

import pytest
import test_verification_regressions as examples

from models.database import Book, Chunk
from services.citation_pages import LocatedPassage
from services import verification_service as vf


CLAIM = "a alma é mortal"
# PDF 3989, p. 85 and PDF 3996, p. 88. Both mention other philosophers nearby.
AUGUSTINE = (
    "Morre Pólemon e sucede Arcesilau, condiscípulo de Zenão, mas formado sob o magistério "
    "de Pólemon. Por isso, como Zenão se lisonjeava de uma doutrina sua sobre o mundo e "
    "principalmente sobre a alma, tema que mantém sempre vigilante a verdadeira filosofia, "
    "dizendo que a alma é mortal e que não há nada fora deste mundo sensível"
)
GREGORY = (
    "Platão se serve para formular a sua teoria filosófica sobre a alma;29 deixemos igualmente "
    "de lado todas as teses do filósofo sucessivo [isto é, de Aristóteles], o qual indagando "
    "habilmente sobre os fenômenos e examinando com cuidado o problema que nesse momento nos "
    "interessa, nos mostrou que a alma é mortal;30 deixemos também de lado os filósofos"
)


@pytest.mark.parametrize("host,text,thinker", [
    ("Santo Agostinho", AUGUSTINE, "Zenão"),
    ("Gregório de Nissa", GREGORY, "Aristóteles"),
    ("Santo Agostinho", "Como Epicuro sustentava que " + CLAIM, "Epicuro"),
    ("Santo Agostinho", "Na opinião de Zenão de Cítio, " + CLAIM, "Zenão de Cítio"),
    ("Santo Agostinho", "Epicuro afirmou que " + CLAIM, "Epicuro"),
    ("Santo Agostinho", "Zenão expunha sua tese, dizendo que " + CLAIM, "Zenão"),
])
def test_report_identifies_the_host_and_the_opinion_without_certifying_either(host, text, thinker):
    start = text.index(CLAIM)
    book = Book(author=host, is_primary_source=True)
    chunk = Chunk(chunk_author=host)
    reporter, primary = vf._provenance(book, chunk, text, start)
    assert not primary
    assert vf._author_name_matches(reporter, host)
    assert vf._reported_opinion(text, start) == thinker
    assert vf._speech(text, start)[0] is None


@pytest.mark.parametrize("lead", [
    "A doutrina de Zenão era outra. Portanto, ",
    "Não foi Zenão quem afirmou que ",
    "Zenão não sustentava que ",
    "Debatemos com Zenão a doutrina da alma, dizendo que ",
    "Ao contrário de Zenão, afirmo que ",
    "Zenão dizia que a alma é imortal; para mim, ",
    "Zenão, o qual estudava filosofia, ouviu Paulo dizer que ",
    "Zenão defendia sua tese, mas os discípulos discordaram, dizendo que ",
    "Confiei na opinião de Zenão, ",
    "Paulo escreveu: “Zenão sustentava que ",
    "Ele sustentava que ",
    "Como diz Zenão: “",
])
def test_report_requires_an_explicit_link_to_this_claim(lead):
    assert vf._reported_opinion(lead + CLAIM, len(lead)) is None


def test_editorial_report_does_not_imply_that_the_book_author_is_reporting():
    book = Book(author="Santo Agostinho", is_primary_source=True)
    chunk = Chunk(chunk_author=book.author, chapter_or_section="Nota do editor")
    assert vf._provenance(book, chunk, AUGUSTINE, AUGUSTINE.index(CLAIM)) == (None, False)


@pytest.mark.parametrize("subject,byline", [
    ("Santo Agostinho", "Santo Agostinho de Hipona"),
    ("São João Crisóstomo", "São João Crisóstomo"),
])
def test_subject_of_an_introductory_study_is_not_its_author(subject, byline):
    book = Book(title=f"Introdução ao estudo de {subject} – Étienne Gilson",
                author=byline, is_primary_source=True)
    chunk = Chunk(chunk_author=byline)
    assert vf._provenance(book, chunk, CLAIM, 0) == (None, False)
    book.author = chunk.chunk_author = "Étienne Gilson"
    assert vf._provenance(book, chunk, CLAIM, 0) == ("Étienne Gilson", True)


def test_hypothetical_belief_is_not_an_assertion_by_the_narrator(verify_report):
    # PDF 4272, p. 140. The example describes an imagined listener's belief.
    lead = ("Por exemplo, suponhamos um homem convencido da verdade das doutri- "
            "nas de Epicuro e, portanto, persuadido de que ")
    result = verify_report(lead + CLAIM + ".", "Santo Agostinho", 140, "Santo Agostinho", CLAIM)
    assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
    assert not result.reference.is_primary_source and not result.author
    assert "hipotético" in result.explanation
    direct = verify_report(lead + "isso é verdade. Para mim, " + CLAIM + ".",
                           "Santo Agostinho", 140, "Santo Agostinho", CLAIM)
    assert direct.status_code == "CONFIRMADA_EXATA"


@pytest.fixture
def verify_report():
    case = examples.VerificationRegressions()
    case.setUp()

    def verify(text, host, page, requested, query):
        hits = case.source(host, text, page=page)

        # Broad term matches miss this passage. Only a phrase search in the
        # printed order finds it, even though the request may use the reverse.
        def search(phrase, **kwargs):
            return hits if kwargs["phrase_only"] and phrase.casefold() == CLAIM else []

        case.service.text_search.search.side_effect = search
        return case.verify(requested, query, hits)

    try:
        yield verify
    finally:
        case.doCleanups()


@pytest.mark.parametrize("host,text,thinker,page", [
    ("Santo Agostinho", AUGUSTINE, "Zenão", 85),
    ("Gregório de Nissa", GREGORY, "Aristóteles", 88),
])
@pytest.mark.parametrize("query", ["A alma é mortal", "Mortal é a alma"])
def test_reported_claim_in_either_order_stays_secondary(verify_report, host, text, thinker, page, query):
    for requested in (host, thinker):
        result = verify_report(text, host, page, requested, query)
        assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
        assert result.author is None
        assert result.reference.is_primary_source is False
        assert result.reference.pdf_page == page
        assert result.matched_excerpt == CLAIM
        assert host in result.explanation and thinker in result.explanation
        assert "opinião" in result.explanation
        assert ("ordem das palavras" in result.explanation) == query.startswith("Mortal")


def test_pdf_relocation_cannot_turn_the_report_into_an_independent_assertion(verify_report, monkeypatch):
    def locate(file, query, excerpt, page, *, accept, **kwargs):
        assert query == excerpt == CLAIM
        text = "Portanto, a alma é mortal. " + AUGUSTINE
        span = vf.exact_span(query, text, accept=accept)
        assert span is not None and span[0] == text.rindex(CLAIM)
        return LocatedPassage(page, text, span, (), None, True)

    monkeypatch.setattr(vf, "_locate", locate)
    result = verify_report(AUGUSTINE, "Santo Agostinho", 85, "Santo Agostinho", "Mortal é a alma")
    assert result.status_code == "CITADA_EM_TEXTO_SECUNDARIO"
    assert result.context_before.endswith("dizendo que")


@pytest.mark.parametrize("text", [
    "Zenão sustentava que a alma é mortal?",
    "Zenão sustentava que a alma é mortal e que a virtude desaparece?",
    "Zenão sustentava que a alma é mortal se isso for provado.",
    "Zenão sustentava que a alma e mortal memória são distintas.",
    "Zenão sustentava que a alma é imortal.",
    "Zenão não sustentava que a alma é mortal.",
    "Alguns diziam que a alma é mortal.",
    "Ao tratar de Zenão, cogitamos que a alma é mortal.",
])
def test_inversion_does_not_supply_a_missing_assertion_or_speaker(verify_report, text):
    result = verify_report(text, "Santo Agostinho", 85, "Santo Agostinho", "Mortal é a alma")
    assert result.status_code == "NAO_ENCONTRADA"
    assert result.reference is None
