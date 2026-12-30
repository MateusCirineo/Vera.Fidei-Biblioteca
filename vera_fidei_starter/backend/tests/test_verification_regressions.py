"""Exercise the citation service with controlled search hits and real source text."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import pymupdf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.config import settings
from models.database import Base, Book, BookFile, Chunk, Translation
from schemas.citation import VerifyCitationRequest
from search.text_search import TextSearchHit
from services import verification_service as vf


PDFS = Path(__file__).resolve().parents[1] / "pdfs"
APOSTOLIC_FATHERS = next(PDFS.glob("9_*Vol._1*.pdf"))
AGAINST_HERESIES = next(PDFS.glob("8_*Vol._4*.pdf"))
APOLOGISTS = next(PDFS.glob("7_*Vol._2*.pdf"))
IRENAEUS = "Santo Irineu de Lião"
IGNATIUS = "Santo Inácio de Antioquia"
CYPRIAN = "São Cipriano de Cartago"
AUGUSTINE = "Santo Agostinho"
THOMAS = "Santo Tomás de Aquino"
GRACE = "A graça não destrói a natureza, mas a aperfeiçoa"
WHEAT = "Sou trigo de Deus, e serei moído pelos dentes das feras"
CHURCH = "Não pode ter Deus por Pai quem não tem a Igreja por Mãe"
POSITIVE = {
    "CONFIRMADA_EXATA", "TRADUCAO_FIEL", "CORRESPONDENCIA_FORTE", "PARAFRASE_PLAUSIVEL",
}


def page_text(pdf, number):
    with pymupdf.open(pdf) as doc:
        return " ".join(doc[number - 1].get_text().split())


class VerificationRegressions(TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        self.enterContext(patch.object(vf, "SessionLocal", self.session))
        self.enterContext(patch.object(settings, "llm_enabled", False))
        self.enterContext(patch.object(vf, "_ENABLE_PDF_PAGE_SCAN", True))
        # Never run startup migrations, create search indexes or seed demo data.
        self.service = object.__new__(vf.VerificationService)
        self.service.scorer = vf.CombinedScorer()
        self.service.classifier = vf.DeterministicClassifier()
        self.service.explainer = vf.ResultExplainer()
        self.service.text_search = Mock()
        self.service.text_search.search_in_chunks.return_value = ([], True)
        self.service.semantic_search = Mock()
        self.service.semantic_search.search.return_value = []

    def source(self, author, *texts, page=1, pdf=None, primary=True, translation=None):
        with self.session() as db:
            book_author = "Padres Apostólicos" if pdf == APOSTOLIC_FATHERS else author
            title = {APOSTOLIC_FATHERS: "Patrística Vol. 1 — Padres Apostólicos",
                     AGAINST_HERESIES: "Contra as Heresias"}.get(pdf, "Obra")
            book = Book(
                title=title, author=book_author, canonical_author=book_author, collection="PT",
                language="la" if translation else "pt", is_primary_source=primary,
            )
            db.add(book)
            db.flush()
            file_id = None
            if pdf:
                file = BookFile(book_id=book.id, original_filename=pdf.name, stored_path=str(pdf))
                db.add(file)
                db.flush()
                file_id = file.id
            hits = []
            for index, text in enumerate(texts):
                chunk = Chunk(
                    book_id=book.id, book_file_id=file_id, text=text, source_fidelity="source_text",
                    sequence_index=index, pdf_page=page + index, chunk_author=author,
                )
                db.add(chunk)
                db.flush()
                if translation:
                    db.add(Translation(chunk_id=chunk.id, language="pt", text=translation))
                hits.append(TextSearchHit(chunk_id=chunk.id, score=1.0, excerpt=text[:350]))
            db.commit()
            return hits

    def verify(self, author, quote, hits):
        self.service.text_search.search.return_value = hits
        return self.service.verify(
            VerifyCitationRequest(quote=quote, attributed_to=author, language="pt")
        )

    def assert_unsupported(self, result):
        self.assertNotIn(result.status_code, POSITIVE, result.matched_excerpt)
        self.assertNotEqual(result.confidence, "Alta")
        if result.reference:
            self.assertTrue(result.matched_excerpt)
        if result.matched_excerpt:
            self.assertIsNotNone(result.reference)

    def test_searches_the_requested_writer_before_judging_another_author(self):
        other = self.source(CYPRIAN, GRACE)
        own = self.source("Agostinho de Hipona", GRACE, page=35)
        self.service.text_search.search_in_chunks.return_value = (own, True)
        result = self.verify(AUGUSTINE, GRACE, other)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertEqual(result.reference.pdf_page, 35)
        self.assertEqual(self.service.text_search.search_in_chunks.call_args.args[1], [own[0].chunk_id])

    def test_other_authors_require_searchable_works_and_a_completed_search(self):
        other = self.source(CYPRIAN, GRACE)
        self.source(AUGUSTINE, "Nota de estudo.", primary=False)
        self.source(AUGUSTINE, "Introdução do editor.")
        with self.session() as db:
            db.get(Chunk, 3).chapter_or_section = "Introdução"
            db.commit()
        result = self.verify(AUGUSTINE, GRACE, other)
        self.assertEqual(result.status_code, "ATRIBUICAO_NAO_VERIFICAVEL")
        self.service.text_search.search_in_chunks.assert_not_called()
        self.source(AUGUSTINE, "O amor é a vida da alma.")
        self.service.text_search.search_in_chunks.return_value = ([], False)
        self.assertEqual(self.verify(AUGUSTINE, GRACE, other).status_code, "AUTORIA_NAO_CONFIRMADA")
        self.service.text_search.search_in_chunks.return_value = ([], True)
        result = self.verify(AUGUSTINE, GRACE, other)
        self.assertEqual(result.status_code, "ATRIBUICAO_DUVIDOSA")
        self.assertEqual(result.author, CYPRIAN)
        self.assertEqual(result.confidence, "Baixa")
        self.service.text_search.search_in_chunks.side_effect = vf.AcervoSearchUnavailable()
        self.assertEqual(self.verify(AUGUSTINE, GRACE, other).status_code, "BUSCA_INDISPONIVEL")

    def test_rechecks_an_anthology_by_the_name_on_each_chunk(self):
        wrong = self.source(CYPRIAN, GRACE)
        own = self.source("Padres Apostólicos", GRACE, page=12)
        with self.session() as db:
            db.get(Chunk, own[0].chunk_id).chunk_author = IGNATIUS
            db.commit()
        self.service.text_search.search_in_chunks.return_value = (own, True)
        result = self.verify("Inácio de Antioquia", GRACE, wrong)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertEqual(result.author, IGNATIUS)

    def test_explicit_credit_is_neither_primary_evidence_nor_the_hosts_own_words(self):
        quote = "Gargalhada inextinguível se levantou entre os deuses afortunados"
        host = "Taciano, o Sírio"
        hits = self.source(host, page_text(APOLOGISTS, 46), page=46, pdf=APOLOGISTS)
        for requested, expected in [("Homero", "CITADA_POR_OUTRO_AUTOR"),
                                    (host, "CITADA_EM_TEXTO_SECUNDARIO"),
                                    ("Platão", "CITADA_EM_TEXTO_SECUNDARIO")]:
            with self.subTest(requested=requested):
                result = self.verify(requested, quote, hits)
                self.assertEqual(result.status_code, expected)
                self.assertIn("Homero", result.explanation)
                self.assertIn("Taciano", result.explanation)
                self.assertFalse(result.reference.is_primary_source)
                self.assertIsNone(result.author)
                self.assertEqual(result.reference.pdf_page, 46)

    def test_named_credit_requires_a_reporting_clause_tied_to_this_passage(self):
        for lead in ["Paulo escreveu: “", "como diz São Paulo: ", "segundo Paulo, “"]:
            with self.subTest(lead=lead):
                hits = self.source(CYPRIAN, lead + GRACE + "”.")
                self.assertEqual(self.verify("Paulo", GRACE, hits).status_code, "CITADA_POR_OUTRO_AUTOR")
        for lead in ["Paulo escreveu sobre o tema. ", "A controvérsia com Paulo. ", "Paulo disse nada. "]:
            with self.subTest(lead=lead):
                hits = self.source(CYPRIAN, lead + GRACE)
                self.assertEqual(self.verify(CYPRIAN, GRACE, hits).status_code, "CONFIRMADA_EXATA")

    def test_credit_survives_introductory_words_but_not_the_close_of_a_quote(self):
        for lead in ["Diz o apóstolo Paulo: “", "Segundo São Paulo, “", "Paulo escreveu: “Vede, pois! "]:
            with self.subTest(lead=lead):
                hits = self.source(CYPRIAN, lead + GRACE + "”.")
                self.assertEqual(self.verify("Paulo", GRACE, hits).status_code, "CITADA_POR_OUTRO_AUTOR")
                self.assert_unsupported(self.verify(CYPRIAN, GRACE, hits))
        hits = self.source(CYPRIAN, "Paulo escreveu: “Vede, pois!”. " + GRACE)
        self.assertEqual(self.verify(CYPRIAN, GRACE, hits).status_code, "CONFIRMADA_EXATA")

    def test_denied_credit_or_self_reference_cannot_certify_another_writer(self):
        for lead in ["Jamais escreveu Paulo: “", "Paulo não escreveu: “", "Não foi Paulo quem disse: “"]:
            with self.subTest(lead=lead):
                hits = self.source(CYPRIAN, lead + GRACE + "”.")
                result = self.verify("Paulo", GRACE, hits)
                self.assertNotEqual(result.status_code, "CITADA_POR_OUTRO_AUTOR")
                self.assert_unsupported(self.verify(CYPRIAN, GRACE, hits))
        hits = self.source("Paulo", "Paulo escreveu: “" + GRACE + "”.")
        self.assertNotEqual(self.verify("Paulo", GRACE, hits).status_code, "CITADA_POR_OUTRO_AUTOR")

    def test_secondary_match_yields_to_a_primary_copy_in_the_authors_scope(self):
        notes = self.source(CYPRIAN, "Como diz Agostinho: “" + GRACE + "”.")
        own = self.source(AUGUSTINE, GRACE)
        self.service.text_search.search_in_chunks.return_value = (own, True)
        result = self.verify(AUGUSTINE, GRACE, notes)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertTrue(result.reference.is_primary_source)

    def test_ingested_editorial_page_overrides_generic_outline_only_on_its_page(self):
        hit = self.source(AUGUSTINE, GRACE, page=15)[0]
        with self.session() as db:
            chunk = db.get(Chunk, hit.chunk_id)
            chunk.chapter_or_section = "Notas"
            for page, primary in ((15, False), (16, True)):
                with self.subTest(page=page):
                    _, actual = vf._provenance(chunk.book, chunk, GRACE, 0, ("Obra",), page=page)
                    self.assertEqual(actual, primary)

    def test_notes_and_reported_speech_are_not_primary_evidence(self):
        for heading, source, quote in [
            ("Notas", "A máxima: Ama e faze o que queres.", "Ama e faze o que queres"),
            ("Explicação", "59 Expressão semelhante, e anterior, à mais conhecida: "
             "“Ama e faze o que quiseres” de In Iohannis 7,8. 60 Ou o amor.",
             "Ama e faze o que quiseres"),
            ("Discurso", "Como Zenão se lisonjeava de uma doutrina sua sobre o mundo "
             "e principalmente sobre a alma, dizendo que a alma é mortal e que não há nada.",
             "a alma é mortal"),
            ("Capítulo", "531 Cf. Lucas 6: 13. Chamou os seus discípulos e escolheu doze "
             "dentre eles. 532 Efésios 1.", "escolheu doze dentre eles"),
        ]:
            with self.subTest(heading=heading):
                hits = self.source(AUGUSTINE, source)
                with self.session() as db:
                    db.get(Chunk, hits[0].chunk_id).chapter_or_section = heading
                    db.commit()
                result = self.verify(AUGUSTINE, quote, hits)
                self.assertEqual(result.status_code, "CITADA_EM_TEXTO_SECUNDARIO")
                self.assertFalse(result.reference.is_primary_source)
                self.assertIsNone(result.author)
        quote = "O bem é digno de ser amado"
        hit = self.source(AUGUSTINE, "7 O bem é digno de ser amado. 8 Assim prossegue a exposição.")
        self.assertEqual(self.verify(AUGUSTINE, quote, hit).status_code, "CONFIRMADA_EXATA")

    def test_unmarked_notes_and_reported_variants_do_not_certify_the_author(self):
        for quote, source in [
            ("Ama e faz o que quiseres", "NOTAS\n“Ama e faze o que quiseres”."),
            ("Mortal é a alma", "Zenão dizia: a alma é mortal."),
            ("Cristo escolheu 12 apóstolos", "Os hereges diziam que o Senhor escolheu doze discípulos."),
        ]:
            with self.subTest(source=source):
                self.assert_unsupported(self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source)))

    def test_numbered_sentence_starting_with_ver_is_not_a_bibliographic_note(self):
        quote = "A caridade é a rainha das virtudes"
        hits = self.source(AUGUSTINE, f"2 Ver a beleza do céu faz bem. {quote}.")
        result = self.verify(AUGUSTINE, quote, hits)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertTrue(result.reference.is_primary_source)

    def test_variants_do_not_turn_questions_negations_or_sentence_breaks_into_support(self):
        for quote, source in [
            ("O Senhor escolheu 12 discípulos", "O Senhor escolheu doze discípulos?"),
            ("O Senhor escolheu 12 discípulos", "O Senhor escolheu doze. Discípulos partiram."),
            ("O salário é 12 moedas", "O salário e doze moedas."),
            ("Cristo escolheu 12 apóstolos", "Não é verdade que o Senhor escolheu doze discípulos."),
            ("Cristo escolheu 2 apóstolos", "O Senhor escolheu dois discípulos."),
            ("Imortal é a alma", "Não é verdadeiro dizer: a alma é imortal."),
            ("Ama e faz o que quiseres", "Ama e faze o que quiseres?"),
            ("Ama e faz o que quiseres", "Não é justo afirmar “Ama e faze o que quiseres”."),
        ]:
            with self.subTest(quote=quote, source=source):
                self.assert_unsupported(self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source)))

    def test_numeric_variant_must_not_cut_a_compound_quantity_at_either_end(self):
        for quote, source in [
            ("O número dos soldados era 12", "O número dos soldados era doze mil."),
            ("2 homens seguiram o Senhor", "Cento e dois homens seguiram o Senhor."),
            ("Doze homens seguiram o Senhor", "1.012 homens seguiram o Senhor."),
            ("O número dos soldados era doze", "O número dos soldados era 12.000."),
        ]:
            with self.subTest(source=source):
                self.assert_unsupported(self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source)))
        for quote, source in [
            ("O número dos soldados era 12", "O número dos soldados era doze."),
            ("2 homens seguiram o Senhor", "Dois homens seguiram o Senhor."),
        ]:
            with self.subTest(source=source):
                result = self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source))
                self.assertEqual(result.status_code, "PARAFRASE_PLAUSIVEL")

    def test_exact_match_keeps_the_denial_introducing_the_claim(self):
        hits = self.source(IRENAEUS, page_text(AGAINST_HERESIES, 310), page=310, pdf=AGAINST_HERESIES)
        result = self.verify(IRENAEUS, "A alma é mortal", hits)
        self.assertEqual(result.status_code, "TEXTO_DIVERGENTE")
        self.assertIn("não podem dizer que a alma é mortal", result.matched_excerpt)
        self.assertEqual(result.reference.pdf_page, 310)

    def test_denied_report_applies_only_to_the_dependent_claim(self):
        quote = "A esperança é inútil"
        denial = "Não se pode afirmar que a esperança é inútil"
        hits = self.source(AUGUSTINE, denial + ".")
        result = self.verify(AUGUSTINE, quote, hits)
        self.assertEqual(result.status_code, "TEXTO_DIVERGENTE")
        self.assertIn(denial, result.matched_excerpt)
        self.assertEqual(self.verify(AUGUSTINE, denial, hits).status_code, "CONFIRMADA_EXATA")
        later = self.source(AUGUSTINE, f"{denial}. {quote}.")
        result = self.verify(AUGUSTINE, quote, later)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertEqual(result.matched_excerpt, quote)

    def test_explicit_denial_is_not_support_for_a_variant(self):
        for quote, source in [
            ("Cristo escolheu 12 apóstolos", "É falso que o Senhor escolheu doze discípulos."),
            ("Cristo escolheu 12 apóstolos", "Não se pode afirmar que o Senhor escolheu doze discípulos."),
            ("Ama e faz o que quiseres", "É falso dizer: ‘Ama e faze o que quiseres’"),
            ("Ama e faz o que quiseres", "É incorreto afirmar que ama e faze o que quiseres."),
        ]:
            with self.subTest(source=source):
                self.assert_unsupported(self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source)))

    def test_equivalent_cardinals_preserve_printed_wording_in_both_directions(self):
        for original, alternate in [("doze", "12"), ("12", "doze"), ("quatorze", "14"), ("2", "duas")]:
            with self.subTest(original=original):
                unit = "testemunhas" if original == "2" else "discípulos"
                quote = f"O Senhor escolheu {alternate} {unit}"
                printed = f"O Senhor escolheu {original} {unit}"
                hits = self.source(AUGUSTINE, "Naquele dia, " + printed + ".", page=207)
                result = self.verify(AUGUSTINE, quote, hits)
                self.assertEqual(result.status_code, "PARAFRASE_PLAUSIVEL")
                self.assertEqual(result.matched_excerpt, printed)
                self.assertEqual(result.reference.pdf_page, 207)
                self.assertEqual(self.verify(AUGUSTINE, printed, hits).status_code, "CONFIRMADA_EXATA")
        hits = self.source(AUGUSTINE, "O Senhor escolheu doze discípulos.")
        for number in ("treze", "13"):
            self.assertEqual(self.verify(AUGUSTINE, f"O Senhor escolheu {number} discípulos", hits).status_code,
                             "TEXTO_DIVERGENTE")
        self.assert_unsupported(self.verify(AUGUSTINE, "O Senhor não escolheu 12 discípulos", hits))

    def test_literal_controls_and_altered_readings_of_the_same_passages(self):
        cases = [
            (AGAINST_HERESIES, 29, IRENAEUS,
             "Doente durante 12 anos, foi curada pela vinda do Senhor, quando tocou a orla da veste",
             "12 anos", "13 anos"),
            (AGAINST_HERESIES, 193, IRENAEUS,
             "imortal e poderoso ao ponto de conceder a imortalidade ao mortal e a eternidade ao temporário",
             "imortal e poderoso", "Mortal e poderoso"),
            (APOSTOLIC_FATHERS, 66, IGNATIUS,
             "Não tenhais Jesus Cristo na boca, desejando, ao mesmo tempo, o mundo",
             "Não tenhais", "Tenhais"),
        ]
        for pdf, page, author, quote, original, change in cases:
            with self.subTest(change=change):
                text = page_text(pdf, page)
                self.assertIn(quote, text)
                hits = self.source(author, text, page=page, pdf=pdf)
                control = self.verify(author, quote, hits)
                self.assertEqual(control.status_code, "CONFIRMADA_EXATA")
                self.assertEqual(control.matched_excerpt.casefold(), quote.casefold())
                self.assertEqual(control.reference.pdf_page, page)
                self.assertTrue(control.reference.pdf_file_id)
                altered = self.verify(author, quote.replace(original, change, 1), hits)
                self.assert_unsupported(altered)
                if altered.matched_excerpt:
                    self.assertIn(original.casefold(), altered.matched_excerpt.casefold())

    def test_latin_and_greek_translation_controls_remain_attached_to_each_source(self):
        # Parallel editions are linked only in the in-memory fixture. There is
        # no translation inserted into the library by running the 90 searches.
        from scripts.check_citations_61 import LANGUAGE_QUERIES
        originals = {key: text for key, _, text, _ in LANGUAGE_QUERIES}
        for language, key, author, translated, opposite in [
            ("la", "G01", CYPRIAN, CHURCH, CHURCH.replace("Não pode", "Pode")),
            ("grc", "G06", IGNATIUS, WHEAT, "Não " + WHEAT.lower()),
        ]:
            with self.subTest(source=key):
                original = originals[key]
                hits = self.source(author, original, translation=translated)
                with self.session() as db:
                    row = db.get(Chunk, hits[0].chunk_id)
                    row.book.language = language
                    row.translations[0].edition_label = "Controle de teste"
                    db.commit()
                response = self.verify(author, translated, hits)
                self.assertEqual(response.status_code, "TRADUCAO_FIEL")
                self.assertEqual(response.original_language, language)
                self.assertEqual(response.matched_excerpt, original)
                self.assertEqual(response.matched_translation, translated)
                self.assertEqual(response.translation_edition, "Controle de teste")
                changed = self.verify(author, opposite, hits)
                self.assert_unsupported(changed)
                self.assertNotEqual(changed.translation_fidelity, "fiel")
                self.assert_unsupported(self.verify(author, translated + " e todos os seus discípulos", hits))

    def test_patrology_collection_does_not_identify_an_individual_author(self):
        original = "Habere jam non potest Deum patrem, qui Ecclesiam non habet matrem."
        for author in ("Varios Padres Latinos", "Vários Padres Gregos", "Autor desconhecido"):
            with self.subTest(author=author):
                hits = self.source(author, original, page=256)
                result = self.verify(CYPRIAN, original, hits)
                self.assertEqual(result.status_code, "AUTORIA_NAO_CONFIRMADA")
                self.assertIsNone(result.author)
                self.assertEqual(result.matched_excerpt, original.rstrip("."))

    def test_didache_is_an_anonymous_work_not_a_person(self):
        quote = "Existem dois caminhos: um é o caminho da vida, e o outro, o da morte."
        hits = self.source("Didaqué", page_text(APOSTOLIC_FATHERS, 198), page=198, pdf=APOSTOLIC_FATHERS)
        result = self.verify("Didaqué", quote, hits)
        self.assertEqual(result.status_code, "AUTORIA_NAO_CONFIRMADA")
        self.assertIsNone(result.author)
        self.assertEqual(result.reference.pdf_page, 198)
        changed = self.verify("Didaqué", quote.replace("dois", "três"), hits)
        self.assertEqual(changed.status_code, "TEXTO_DIVERGENTE")
        self.assertIn("dois caminhos", changed.matched_excerpt)

    def test_phrase_retry_respects_negation_and_editorial_provenance(self):
        other = self.source(IGNATIUS, "Caminho de paz.")
        intro = self.source(IGNATIUS, "O credo diz genitum non factum, gerado não criado.", primary=False)
        for quote, expected in [("genitum non factum", "CITADA_EM_TEXTO_SECUNDARIO"),
                                ("genitum factum", "TEXTO_DIVERGENTE")]:
            self.service.text_search.search.side_effect = [other, intro]
            result = self.verify(IGNATIUS, quote, other)
            self.assertEqual(result.status_code, expected)
            self.assertIsNone(result.author)
            self.assertTrue(self.service.text_search.search.call_args.kwargs["phrase_only"])

    def test_negator_is_not_a_third_content_word_for_an_inversion(self):
        unrelated = self.source("Varios Padres Latinos", "Credo Spiritum sanctum, non factum, nec creatum, nec genitum.")
        intro = self.source(IGNATIUS, "O credo diz genitum non factum, gerado não criado.", primary=False)
        self.service.text_search.search.side_effect = [unrelated, intro]
        result = self.verify(IGNATIUS, "genitum non factum", unrelated)
        self.assertEqual(result.status_code, "CITADA_EM_TEXTO_SECUNDARIO")
        self.assertIsNone(result.author)
        self.assertEqual(result.matched_excerpt, "genitum non factum")

    def test_negative_preserved_in_translation_and_in_original_portuguese(self):
        for translated in (False, True):
            with self.subTest(translated=translated):
                if translated:
                    hits = self.source(
                        CYPRIAN, "Habere non potest Deum patrem qui ecclesiam non habet matrem.",
                        translation=CHURCH + ".",
                    )
                else:
                    hits = self.source(CYPRIAN, CHURCH + ".")
                control = self.verify(CYPRIAN, CHURCH, hits)
                expected = "TRADUCAO_FIEL" if translated else "CONFIRMADA_EXATA"
                self.assertEqual(control.status_code, expected)
                self.assertIsNotNone(control.reference)
                if translated:
                    self.assertIn(CHURCH, control.matched_translation)
                altered = self.verify(CYPRIAN, CHURCH.replace("Não pode", "Pode"), hits)
                self.assert_unsupported(altered)
                self.assertNotEqual(altered.translation_fidelity, "fiel")

    def test_editorial_introduction_does_not_certify_the_author_of_the_letter(self):
        author = "São Clemente de Roma"
        intro = page_text(APOSTOLIC_FATHERS, 12)
        self.assertIn("INTRODUÇÃO", intro)
        hits = self.source(author, intro, page=12, pdf=APOSTOLIC_FATHERS)
        result = self.verify(author, "Não se trata de uma pergunta retórica", hits)
        self.assert_unsupported(result)
        self.assertTrue(result.matched_excerpt)
        self.assertFalse(result.reference.is_primary_source)
        self.assertEqual(result.reference.pdf_page, 12)

    def test_numbered_sentence_in_the_letter_remains_exact(self):
        author = "São Clemente de Roma"
        quote = "Cristo está entre os humildes, e não entre aqueles que se sobrepõem ao seu rebanho"
        text = page_text(APOSTOLIC_FATHERS, 25)
        self.assertIn("1" + quote, text)
        hits = self.source(author, text, page=25, pdf=APOSTOLIC_FATHERS)
        result = self.verify(author, quote, hits)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertEqual(result.matched_excerpt, quote)
        self.assertTrue(result.reference.is_primary_source)
        self.assertEqual(result.reference.pdf_page, 25)

    def test_secondary_source_neither_confirms_nor_disproves_authorship(self):
        for previous in ("Tratado sobre a graça.", "Em outro capítulo discutiremos Santo Tomás de Aquino."):
            with self.subTest(previous=previous):
                hits = self.source(AUGUSTINE, previous, GRACE, primary=False)
                result = self.verify(THOMAS, GRACE, hits[1:])
                self.assert_unsupported(result)
                self.assertNotEqual(result.status_code, "ATRIBUICAO_DUVIDOSA")
                self.assertIn(GRACE, result.matched_excerpt)
                self.assertFalse(result.reference.is_primary_source)

    @patch.object(vf, "_ALWAYS_RUN_SEMANTIC", False)
    def test_retry_when_text_hits_do_not_support_the_quote(self):
        unrelated = self.source(AUGUSTINE, "Estamos na cidade e caminhamos juntos.")
        note = self.source(AUGUSTINE, "59 Expressão semelhante: “Ama e faze o que quiseres”.")
        query = "Ama e faz o que quiseres"
        self.service.text_search.search.side_effect = [unrelated, note]
        result = self.verify(AUGUSTINE, query, unrelated)
        self.assertEqual(result.status_code, "CITADA_EM_TEXTO_SECUNDARIO")
        self.assertEqual(self.service.text_search.search.call_args.args[0], "ama e faze o que quiseres")
        self.service.semantic_search.search.assert_not_called()

    @patch.object(vf, "_ALWAYS_RUN_SEMANTIC", False)
    def test_retry_keeps_the_original_query_and_does_not_confirm_altered_numbers(self):
        unrelated = self.source(AUGUSTINE, "Deus escolheu em Cristo os seus membros.")
        passage = self.source(AUGUSTINE, "O Senhor escolheu doze discípulos.")
        for n, status in [(12, "PARAFRASE_PLAUSIVEL"), (13, "TEXTO_DIVERGENTE")]:
            self.service.text_search.search.side_effect = [unrelated, passage]
            result = self.verify(AUGUSTINE, f"Cristo escolheu {n} apóstolos", unrelated)
            self.assertEqual(result.status_code, status)
            self.assertEqual(result.matched_excerpt, "O Senhor escolheu doze discípulos")

    @patch.object(vf, "_ALWAYS_RUN_SEMANTIC", False)
    def test_semantic_retry_runs_once_after_unusable_lexical_hits(self):
        quote = "A caridade transforma o coração e ilumina a inteligência"
        unrelated = self.source(AUGUSTINE, "O amor traz paz.")
        matched = self.source(AUGUSTINE, quote)
        self.service.semantic_search.search.return_value = matched
        result = self.verify(AUGUSTINE, quote, unrelated)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.service.semantic_search.search.assert_called_once()
        self.service.semantic_search.search.reset_mock()
        self.assertEqual(self.verify(AUGUSTINE, quote, matched).status_code, "CONFIRMADA_EXATA")
        self.service.semantic_search.search.assert_not_called()

    @patch.object(vf, "_ALWAYS_RUN_SEMANTIC", False)
    def test_unavailable_semantic_retry_is_not_reported_as_a_missing_quote(self):
        unrelated = self.source(AUGUSTINE, "Um trecho sem relevância para o tema procurado.")
        self.service.semantic_search.search.side_effect = RuntimeError("modelo indisponível")
        result = self.verify(AUGUSTINE, "A esperança é um bem da alma", unrelated)
        self.service.semantic_search.search.assert_called_once()
        self.assertEqual(result.status_code, "BUSCA_INDISPONIVEL")
        self.assertIsNone(result.reference)

    def test_maxim_spelling_variants_keep_the_source_and_its_provenance(self):
        quote = "Ama e faz o que quiseres"
        for printed in ("Ama e faze o que queres", "Ama e faze o que quiseres"):
            hits = self.source(AUGUSTINE, printed + ".")
            note = self.source(AUGUSTINE, f"59 Expressão semelhante à mais conhecida: “{printed}”.")
            result = self.verify(AUGUSTINE, quote, note)
            self.assertEqual(result.status_code, "CITADA_EM_TEXTO_SECUNDARIO")
            self.assertEqual(result.matched_excerpt, printed)
            self.assertFalse(result.reference.is_primary_source)
            primary = self.verify(AUGUSTINE, quote, note + hits)
            self.assertEqual(primary.status_code, "PARAFRASE_PLAUSIVEL")
            self.assertEqual(primary.matched_excerpt, printed)
            self.assert_unsupported(self.verify(AUGUSTINE, quote + " com o dinheiro dos outros", hits))
            self.assert_unsupported(self.verify(AUGUSTINE, "Não " + quote, hits))

    def test_maxims_require_substantiation_in_the_actual_passage(self):
        for quote, source in (
            ("Ama e faz o que quiseres", "Concede-me o que me ordenas, e ordena o que quiseres."),
            ("Ama e faz o que quiseres com o dinheiro dos outros", "Ama e faz o que quiseres."),
            ("Podemos amar o que não conhecemos", "Ninguém pode amar algo totalmente desconhecido."),
            (GRACE.replace("não ", ""), GRACE),
        ):
            with self.subTest(quote=quote):
                author = THOMAS if source == GRACE else AUGUSTINE
                self.assert_unsupported(self.verify(author, quote, self.source(author, source)))

    def test_faithful_negative_maxim_is_still_confirmed(self):
        quote = "Ninguém pode amar algo totalmente desconhecido"
        hits = self.source(AUGUSTINE, quote + ".", page=187)
        result = self.verify(AUGUSTINE, quote, hits)
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")
        self.assertEqual(result.matched_excerpt, quote)
        self.assertEqual(result.reference.pdf_page, 187)

    def test_excerpt_context_and_page_come_from_one_occurrence_even_for_a_neighbor_hit(self):
        pages = [page_text(APOSTOLIC_FATHERS, n) for n in range(64, 68)]
        before, found, after = pages[1].partition(WHEAT)
        self.assertEqual(found, WHEAT)
        hits = self.source(IGNATIUS, *pages, page=64, pdf=APOSTOLIC_FATHERS)
        for index in (1, 2):
            with self.subTest(hit_page=64 + index):
                r = self.verify(IGNATIUS, WHEAT, [hits[index]])
                self.assertEqual(r.status_code, "CONFIRMADA_EXATA")
                self.assertEqual(r.reference.pdf_page, 65)
                self.assertEqual(r.matched_excerpt, WHEAT)
                self.assertNotIn(WHEAT, r.context_before or "")
                self.assertTrue((r.context_before or "").strip().endswith(before.strip()[-30:]))
                self.assertTrue((r.context_after or "").strip().startswith(after.strip()[:30]))

    def test_neighbor_does_not_inherit_author_page_or_translation_of_search_hit(self):
        quote = "O amor de Deus permanece para sempre"
        hits = self.source(AUGUSTINE, "Consideremos a esperança.", quote, page=5)
        with self.session() as db:
            second = db.get(Chunk, hits[1].chunk_id)
            second.chunk_author = CYPRIAN
            db.add(Translation(chunk_id=hits[0].chunk_id, language="pt", text="Uma tradução alheia."))
            db.commit()
        result = self.verify(AUGUSTINE, quote, hits[:1])
        self.assertEqual(result.status_code, "ATRIBUICAO_DUVIDOSA")
        self.assertEqual(result.reference.pdf_page, 6)
        self.assertIsNone(result.matched_translation)
        self.assertNotEqual(result.author, AUGUSTINE)
        with self.session() as db:
            db.get(Chunk, hits[1].chunk_id).source_fidelity = "unverified_ocr"
            db.commit()
        result = self.verify(CYPRIAN, quote, hits[:1])
        self.assert_unsupported(result)

    def test_search_outage_does_not_claim_absence_from_the_collection(self):
        self.service.text_search = object.__new__(vf.TextSearchClient)
        self.service.text_search.es = Mock()
        self.service.text_search.es.search.side_effect = ConnectionError("offline")
        result = self.service.verify(VerifyCitationRequest(quote=GRACE, attributed_to=THOMAS, language="pt"))
        self.assertEqual(result.status_code, "BUSCA_INDISPONIVEL")

    def test_missing_collection_and_omitted_author_keep_the_located_evidence(self):
        hits = self.source(THOMAS, GRACE)
        with self.session() as db:
            db.get(Book, 1).collection = None
            db.commit()
        result = self.verify("Desconhecido", GRACE, hits)
        self.assertEqual(result.status_code, "AUTORIA_NAO_CONFIRMADA")
        self.assertEqual(result.matched_excerpt, GRACE)
        self.assertFalse(result.reference.collection)

    def test_titles_do_not_hide_an_author_alias(self):
        quote = "Doente durante 12 anos, foi curada pela vinda do Senhor"
        result = self.verify(IRENAEUS, quote, self.source("Santo Ireneu de Lião", quote))
        self.assertEqual(result.status_code, "CONFIRMADA_EXATA")

    def test_person_heading_owns_its_section_even_if_chunk_lists_a_different_work(self):
        quote = "Diga-me agora o Flecheiro certeiro como Zéfiro matou Jacinto."
        hits = self.source("Carta a Diogneto", page_text(APOLOGISTS, 47), page=47, pdf=APOLOGISTS)
        for name, code in (("Taciano, o Sírio", "CONFIRMADA_EXATA"),
                           ("Carta a Diogneto", "AUTORIA_NAO_CONFIRMADA"),
                           ("Teófilo de Antioquia", "ATRIBUICAO_NAO_VERIFICAVEL")):
            with self.subTest(name=name):
                result = self.verify(name, quote, hits)
                self.assertEqual(result.status_code, code)
                self.assertEqual(result.author, "Taciano, o Sírio")
                self.assertEqual(result.reference.pdf_page, 47)

    def test_justin_name_variants_resolve_to_the_same_person_without_matching_namesakes(self):
        quote = "Deus não tem necessidade de nenhuma oferta material dos homens"
        hits = self.source("São Justino Mártir", quote)
        for name in ("São Justino de Roma", "Justino de Roma", "S. Justino Mártir",
                     "São Justino Mártir", "Justino, o Mártir", "Justino Martir"):
            with self.subTest(name=name):
                self.assertEqual(self.verify(name, quote, hits).status_code, "CONFIRMADA_EXATA")
        for name in ("Justino de Jerusalém", "Justino Mártir de outra cidade", "Justino II"):
            with self.subTest(name=name):
                self.assert_unsupported(self.verify(name, quote, hits))

    def test_unregistered_suffix_does_not_prove_identity(self):
        self.assertFalse(vf._author_name_matches("Clemente", "Clemente de Alexandria"))
        self.assertFalse(vf._author_name_matches("João", "São João Crisóstomo"))
        self.assertTrue(vf._author_name_matches("Sto. Inácio de Antioquia", IGNATIUS))
        self.assertTrue(vf._author_name_matches("Sto. Tomás de Aquino", THOMAS))

    def test_title_is_not_an_author_even_without_a_pdf_outline(self):
        quote = "O homem aprende a conhecer as coisas da fé."
        for title in ("Carta a Diogneto", "Confissões", "Contra as Heresias", "Carta a Policarpo"):
            with self.subTest(title=title):
                r = self.verify(title, quote, self.source(title, quote))
                self.assertEqual(r.status_code, "AUTORIA_NAO_CONFIRMADA")
                self.assertIsNone(r.author)
        self.assert_unsupported(self.verify("Confissões", quote, self.source(AUGUSTINE, quote)))

    def test_person_mentioned_in_single_author_chapter_does_not_take_ownership(self):
        book = Book(author=AUGUSTINE, canonical_author=AUGUSTINE, is_primary_source=True)
        author, primary = vf._provenance(book, Chunk(chunk_author=AUGUSTINE), "Texto", 0, ("Clemente Romano",))
        self.assertTrue(primary)
        self.assertTrue(vf._author_name_matches(AUGUSTINE, author))

    def test_inversion_skips_a_conditional_to_find_the_assertion_in_its_own_chunk(self):
        conditional = "Mas confia-se que a alma é imortal se se prova que também nela está a verdade."
        assertion = "Portanto, a alma é imortal: creia em seus raciocínios."
        hits = self.source(AUGUSTINE, conditional, assertion, page=73)
        result = self.verify(AUGUSTINE, "Imortal é a alma", hits[:1])
        self.assertEqual(result.status_code, "PARAFRASE_PLAUSIVEL")
        self.assertEqual(result.reference.pdf_page, 74)
        self.assertEqual(result.matched_excerpt, "a alma é imortal")
        self.assertTrue(result.context_before.endswith("Portanto,"))
        self.assertTrue(result.context_after.startswith(": creia"))

    def test_inversion_does_not_use_a_conditional_or_a_question_as_a_conclusion(self):
        hits = self.source(AUGUSTINE, "Acaso a alma é imortal? A alma é imortal se isso se provar.")
        self.assert_unsupported(self.verify(AUGUSTINE, "Imortal é a alma", hits))

    def test_predicate_inversion_supports_a_variant_but_never_an_exact_match(self):
        for quote, source, printed in [
            ("Imortal é a alma", "Portanto, a alma é imortal.", "a alma é imortal"),
            ("Fiel é o Senhor", "O Senhor é fiel.", "O Senhor é fiel"),
            ("A alma é imortal", "Imortal é a alma!", "Imortal é a alma"),
        ]:
            with self.subTest(quote=quote):
                result = self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source))
                self.assertEqual(result.status_code, "PARAFRASE_PLAUSIVEL")
                self.assertEqual(result.matched_excerpt, printed)
                self.assertNotEqual(result.confidence, "Alta")
        for quote, source in [
            ("Mortal é a alma", "Seu corpo mortal e a alma humana."),
            ("Mortal é a alma", "Portanto a alma é imortal."),
            ("Imortal é a alma", "A alma não é imortal."),
            ("Imortal é a alma", "Acaso a alma é imortal?"),
            ("Imortal é a alma", "A alma é imortal?"),
            ("Imortal é a alma", "A alma e imortal memória."),
            ("O homem ama Deus", "Deus ama o homem."),
            ("Maria é a mãe", "A mãe é Maria."),
        ]:
            with self.subTest(source=source):
                self.assert_unsupported(self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source)))

    def test_apostolic_call_uses_a_complete_frame_and_checks_the_quantity(self):
        hits = self.source(AUGUSTINE, "Não foi sem razão que o Senhor escolheu doze discípulos.")
        for n in ("12", "doze", "13", "treze"):
            response = self.verify(AUGUSTINE, f"Cristo escolheu {n} apóstolos", hits)
            expected = "PARAFRASE_PLAUSIVEL" if n in {"12", "doze"} else "TEXTO_DIVERGENTE"
            self.assertEqual(response.status_code, expected)
            self.assertEqual(response.matched_excerpt, "o Senhor escolheu doze discípulos")
        for other in ("O Senhor não escolheu doze discípulos.", "O bispo escolheu doze discípulos.",
                      "O Senhor escolheu doze livros.", "O Senhor escolheu doze. Discípulos partiram."):
            self.assert_unsupported(self.verify(AUGUSTINE, "Cristo escolheu 12 apóstolos",
                                                self.source(AUGUSTINE, other)))

    def test_incidental_overlap_does_not_claim_a_contradiction(self):
        for quote, source in [
            ("Ama e faz o que quiseres", "Ele se irritará se o quiseres adorar, pois ele é bom e ama a Deus."),
            ("Imortal é a alma", "A alma contempla o Deus imortal."),
            ("Cristo escolheu 12 apóstolos", "Deus escolheu em Cristo os seus membros antes da criação do mundo."),
            ("Destrói a esperança", "E, por isso, não destrói totalmente a razão de esperança."),
            ("Podemos amar o que não conhecemos",
             "Nesta vida não podemos amar a Deus perfeitamente, pois não conhecemos Deus perfeitamente."),
        ]:
            with self.subTest(quote=quote):
                result = self.verify(AUGUSTINE, quote, self.source(AUGUSTINE, source))
                self.assertEqual(result.status_code, "NAO_ENCONTRADA", result.matched_excerpt)

    def test_changed_readings_show_the_original_on_the_correct_page(self):
        from scripts.check_citations_61 import EXTRA_QUERIES
        queries = {key: (name, text) for key, name, text, _ in EXTRA_QUERIES}
        justin = next(PDFS.glob("10_*Vol._3*.pdf"))
        for i, pdf, page in [
            (2, APOSTOLIC_FATHERS, 54), (4, APOSTOLIC_FATHERS, 86),
            (6, AGAINST_HERESIES, 139), (7, justin, 24), (8, APOLOGISTS, 159),
            (11, APOLOGISTS, 121), (12, APOLOGISTS, 42),
        ]:
            with self.subTest(case=i):
                name, query = queries[f"M{i:02}"]
                literal = queries[f"L{i:02}"][1].rstrip(".")
                hits = self.source(name, page_text(pdf, page), page=page, pdf=pdf)
                self.assertEqual(self.verify(name, literal, hits).status_code, "CONFIRMADA_EXATA")
                changed = self.verify(name, query, hits)
                self.assertEqual(changed.status_code, "TEXTO_DIVERGENTE")
                self.assertIn(literal, changed.matched_excerpt)
                self.assertEqual(changed.reference.pdf_page, page)

    def test_author_mentioned_in_third_person_in_an_edition_comment(self):
        text = 'TESES CARACTERÍSTICAS DE UM AUTOR. Para Santo Tomás, a razão é esta. “' + GRACE + '”.'
        result = self.verify(THOMAS, GRACE, self.source(THOMAS, text))
        self.assertEqual(result.status_code, "CITADA_EM_TEXTO_SECUNDARIO")
        self.assertFalse(result.reference.is_primary_source)
        self.assertIsNone(result.author)

    def test_variation_can_drop_an_adverb_but_not_a_negation(self):
        hits = self.source(CYPRIAN, CHURCH + ".")
        variant = CHURCH.replace("pode ter", "pode já ter")
        approximation = self.verify(CYPRIAN, variant, hits)
        self.assertEqual(approximation.status_code, "PARAFRASE_PLAUSIVEL")
        self.assertNotIn("Use como paráfrase", approximation.explanation)
        self.assertIn("sentido", approximation.explanation)
        result = self.verify(CYPRIAN, variant.replace("Não pode", "Pode"), hits)
        self.assertEqual(result.status_code, "TEXTO_DIVERGENTE")
        self.assertIn("Não pode", result.matched_excerpt)
