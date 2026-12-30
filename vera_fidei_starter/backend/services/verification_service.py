import logging
import hashlib
import os
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

import pymupdf
from langdetect import LangDetectException
from langdetect.detector_factory import DetectorFactory, PROFILES_DIRECTORY
from sqlalchemy import or_

from services.citation_integrity import (
    Comparison, compare, content_terms, exact_span, imperative_contrast, numbered_note_lead, quantity,
    normalize as _normalize_for_search, predicate_wording,
    normalize_with_offsets as _normalize_for_search_with_offsets,
)
from services.citation_pages import locate_passage
from services.citation_variants import (
    assertion_context, call_span, inversion_span, inverted_wording, numeric_context, numeric_span,
    search_variants, supported_context,
)

from models.database import SessionLocal, Chunk, Book, BookFile, Translation, VerifiedPassage, init_db
from schemas.citation import VerifyCitationRequest, VerifyCitationResponse, MatchReference, RelatedPassage
from search.text_search import AcervoSearchUnavailable, TextSearchClient
from search.semantic_search import SemanticSearchClient
from confidence.scorer import CombinedScorer
from confidence.classifier import ClassificationResult, DeterministicClassifier
from confidence.explainer import ResultExplainer
from storage.pdf_storage import get_pdf_storage
from services.source_fidelity_service import (
    PUBLIC_SOURCE_FIDELITIES,
    VerifiedPassageCandidate,
    normalize_literal,
    select_verified_passage,
)
from utils.language import (
    normalize_lang as _normalize_lang,
    detect_latin_heuristic,
    detect_script_heuristic,
    TRANSLATION_LANGS, classify_book,
)
from utils.author_detection import (
    detect_author,
    detect_canonical_title,
    PATRISTIC_AUTHORS, PERSON_ALIASES, WORK_AUTHOR_ALIASES,
)


_log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _language_factory() -> DetectorFactory:
    # A fresh detector per request, with reproducible choices even on short quotations.
    factory = DetectorFactory()
    factory.load_profile(PROFILES_DIRECTORY)
    factory.set_seed(0)
    return factory


def _detect_language(text: str, hint: str | None = None) -> str:
    """
    Detecta o idioma da query.
    Prioridade: hint > script Unicode (grego/siríaco/copta/etc.) > heurística latina > langdetect.
    "unknown" ≠ "la": evita enviesar o boosting de busca.
    """
    if hint:
        return _normalize_lang(hint)
    # Scripts não-latinos detectados por blocos Unicode antes de qualquer heurística
    script = detect_script_heuristic(text)
    if script:
        return script
    if detect_latin_heuristic(text):
        return "la"
    try:
        detector = _language_factory().create()
        detector.append(text)
        return detector.detect()
    except LangDetectException:
        return "unknown"


def _author_core(value: str) -> str:
    norm = _normalize_for_search(value, keep_numbers=True)
    return re.sub(r"^(?:santo|santa|sao|sto|sta|s|beato|beata|papa|padre)\s+", "", norm)


_PERSON_NAMES = {_author_core(name): name for name in PATRISTIC_AUTHORS}
_PERSON_NAMES.update({_author_core(k): v for k, v in PERSON_ALIASES.items()})
_WORK_NAMES = {_normalize_for_search(k) for k in WORK_AUTHOR_ALIASES} | {
    "didaque", "didache", "doutrina dos doze apostolos",
}
_WORK_PREFIX = re.compile(r"^(?:(?:primeira|segunda|terceira|[ivx]+) )?(?:cartas?|epistolas?|homilias?|tratado|discurso|dialogo|apologia|sermoes|sermao|comentario)\b")


def _is_work(value: str | None) -> bool:
    key = _normalize_for_search(value or "")
    return key in _WORK_NAMES or bool(_WORK_PREFIX.match(key))


def _registered_person(value: str) -> str | None:
    return _PERSON_NAMES.get(_author_core(value))


def _canonical_name(value: str) -> str:
    return _registered_person(value) or value


def _author_name_matches(left: str | None, right: str | None) -> bool:
    if not left or not right or _is_work(left) or _is_work(right):
        return False
    first, second = (_author_core(_canonical_name(v)) for v in (left, right))
    # A shared first name is not enough evidence to identify two writers.
    return bool(first and first == second)


def _author_matches(attributed_to: str, book, chunk=None) -> bool:
    if not book:
        return False
    named = getattr(chunk, "chunk_author", None)
    if named and not _collective(named):
        return _author_name_matches(attributed_to, named)
    return any(_author_name_matches(attributed_to, name) for name in (book.author, book.canonical_author))


def _collective(name: str | None) -> bool:
    return _normalize_for_search(name or "") in {
        "padres apostolicos", "padres apologistas", "varios", "varios autores",
        "varios padres latinos", "varios padres gregos", "varios padres orientais",
        "padres latinos", "padres gregos", "padres orientais",
        "vvaa", "vv aa", "coletanea", "anonimo", "desconhecido", "autor desconhecido",
    }


_EDITORIAL_HEADING = re.compile(
    r"^(?:\d+\s+|[ivxlcdm]+\s+)?(?:introducao|prefacio|apresentacao|prologo do editor|"
    r"notas(?:$| (?:de|do|da|dos|das|explicativas|finais)\b)|"
    r"nota (?:do|da) (?:editor|tradutor|editora)|comentario editorial|bibliografia|"
    r"estudo introdutorio|sumario|indice|teses caracteristicas)\b"
)


def _author_scope(db, requested: str) -> list[int]:
    """Resolve names from the catalogue, including authors within a collection."""
    books = db.query(Book.id, Book.canonical_author, Book.author).filter(Book.is_primary_source.is_(True))
    owned = {key for key, canonical, name in books if _author_name_matches(requested, canonical or name)}
    names = db.query(Chunk.chunk_author).filter(Chunk.chunk_author.isnot(None)).distinct()
    aliases = {name for name, in names if _author_name_matches(requested, name)}
    if not owned and not aliases:
        return []
    rows = db.query(Chunk.id, Chunk.book_id, Chunk.chunk_author, Chunk.chapter_or_section).join(
        Book, Book.id == Chunk.book_id,
    ).filter(
        Book.is_primary_source.is_(True),
        or_(Chunk.book_id.in_(owned), Chunk.chunk_author.in_(aliases)),
        Chunk.source_fidelity != "unverified_ocr",
    )
    return [cid for cid, bid, name, section in rows
            if (name in aliases or (bid in owned and (not name or _collective(name))))
            and not _EDITORIAL_HEADING.match(_normalize_for_search(section or ""))]


_NAME = r"[A-ZÀ-ÖØ-Þ][^\W\d_]+(?:\s+(?:(?:de|da|do|dos|das)\s+)?[A-ZÀ-ÖØ-Þ][^\W\d_]+){0,4}"
_CREDIT = re.compile(
    rf"(?:\b(?i:diz|escreve|escreveu|disse|afirma|afirmou|segundo)\s+"
    rf"(?:(?i:o apóstolo|o profeta|o poeta)\s+)?({_NAME})"
    rf"|\b({_NAME})\s+(?i:diz|disse|escreveu|escreve|afirma|afirmou))"
    r'\s*(?::\s*["“«‘]?|,?\s*["“«‘])\s*$'
)


_CATENA_HEADING = re.compile(
    r"(?<!\w)(?:(?P<name>[A-ZÀ-ÖØ-Þ]{2,}(?:\s+[A-ZÀ-ÖØ-Þ]{2,}){0,5}"
    rf"|(?:São|Santo|Santa)\s+{_NAME})\s*:"
    r"|(?i:Mateus|Marcos|Lucas|João)\s+\d{1,3}\s*[:,]\s*\d+(?:\s*[–-]\s*\d+)?)"
)


def _catena_section(
    text: str, span: tuple[int, int],
) -> tuple[str, tuple[int, int], str | None] | None:
    """Limit a passage to its local commentator, including unknown headings."""
    left, right, name = 0, len(text), None
    for heading in _CATENA_HEADING.finditer(text):
        if heading.start() >= span[1]:
            right = heading.start()
            break
        if heading.end() > span[0]:
            return None
        left = heading.start()
        name = heading["name"]
    lead = text[left:span[0]]
    # The heading identifies the commentary, not words quoted inside it.
    if (re.search(r'["“«][^"”»]*$', lead)
            or re.search(r"\b(?:respondeu|disse|perguntou|escreveu|diz)(?:-lhe)?\s*:\s*[^;.!?]*$", lead, re.I)):
        name = None
    return text[left:right], (span[0] - left, span[1] - left), _registered_person(name) if name else None


def _speech(text: str, start: int) -> tuple[str | None, bool]:
    """Return explicit credit and whether the surrounding attribution is denied."""
    lead = text[max(0, start - 480):start]
    # An excerpt may start inside a longer quotation, but a closing delimiter
    # ends that credit even when the two statements have the same subject.
    opening = re.search(r'["“«‘][^"“”«»‘’]*$', lead)
    if opening:
        lead = lead[:opening.start() + 1]
    clause = _normalize_for_search(re.split(r"[.!?;]", lead)[-1])
    if re.search(r"\b(?:nao|nunca|jamais)\b.{0,50}\b(?:diz|disse|escreve|escreveu|afirma|afirmou)\b", clause):
        return None, True
    match = _CREDIT.search(lead)
    if not match:
        return None, False
    name = " ".join((match[1] or match[2]).split())
    if _is_work(name) or _collective(name):
        return None, False
    return name, False


_OPINION = re.compile(
    rf"(?:(?:^|, )(?i:na opinião|segundo a doutrina|segundo a tese) de ({_NAME}),"
    rf"|(?:^|, )(?:(?i:como|mas|pois) )?({_NAME}) "
    r"(?:(?:dizia|diz|disse|afirma|afirmava|afirmou|defende|defendia|defendeu|"
    r"sustenta|sustentava|sustentou|ensinava|ensinou) que"
    r"|(?:se lisonjeava de|defendia|expunha|sustentava) (?:uma |a )?"
    r"(?:(?:doutrina|opinião|tese) sua|sua (?:doutrina|opinião|tese))"
    r"(?: sobre [^A-ZÀ-ÖØ-Þ,]{1,120})?(?:, (?:tema|assunto|questão) que [^A-ZÀ-ÖØ-Þ,]{1,100})?"
    r", (?:dizendo|afirmando|defendendo|sustentando) que)"
    rf"|\b({_NAME})\]?, (?:o qual|a qual),? (?:\w+ndo [^A-ZÀ-ÖØ-Þ,]{{1,180}}, )?"
    r"(?:nos )?(?:mostrou|demonstrou|afirmou|sustentou) que"
    rf"|(?:^|, )(?i:disse|afirmou|escreveu|ensinou|sustentou|diz|afirma|escreve) ({_NAME}) que)$"
)


def _reported_opinion(text: str, start: int) -> str | None:
    """Identify a named subject of indirect speech, never a literal quotation."""
    # Keep punctuation and capitals: another sentence, quotation or named
    # subject between the philosopher and the reporting verb breaks the link.
    clause = re.split(r'[.!?;:"“”«»]', text[max(0, start - 480):start])[-1]
    match = _OPINION.search(" ".join(clause.split()))
    if not match or _speech(text, start)[0]:
        return None
    name = next(value for value in match.groups() if value)
    if name.casefold() in {"ele", "ela", "eu", "ninguém", "alguém", "quem", "este", "esta"}:
        return None
    if _is_work(name) or _collective(name):
        return None
    return name


def _reported_inversion_context(text: str, span: tuple[int, int]) -> bool:
    """Allow a complete dependent claim, including the first of two 'que' clauses."""
    start, end = span
    tail = text[end:].lstrip()
    if re.match(r"e\s+que\b", tail, re.I):
        if re.match(r"[^.!?;]*\?", tail):
            return False
    elif tail and tail[0] not in ".!;:":
        return False
    return supported_context(text, span) and _reported_opinion(text, start) is not None


def _hypothetical_belief(text: str, start: int) -> bool:
    lead = text[max(0, start - 300):start]
    return bool(re.search(
        r"\b(?:suponhamos|imaginemos)\b[^.!?;:]{0,220}\b(?:persuadid|convencid)[oa]s?\s+de\s+que\s*$",
        lead, re.I,
    ))


def _provenance(book, chunk, text: str, start: int, toc: tuple[str, ...] = (), *,
                page: int | None = None) -> tuple[str | None, bool]:
    """Identify who owns this passage. A name mentioned in prose is not an attribution."""
    headings = toc
    # A numbered first paragraph under an addressed book can be the author's
    # own introduction. Require both the nested outline and the printed lines.
    if len(toc) >= 2 and _normalize_for_search(toc[-1]) == "introducao":
        parent = _normalize_for_search(toc[-2])
        if re.fullmatch(r"(?:primeiro|segundo|terceiro|quarto|quinto) livro (?:a|ao|aos|contra) \w+(?: \w+){0,4}", parent):
            opening = re.compile(r"^" + re.escape(toc[-2].strip()) + r"\s*\nIntrodução\s*\n1[.)]\s", re.M | re.I)
            if opening.search(text, 0, start):
                headings = toc[:-1]
    if page is None or page == chunk.pdf_page:
        headings = (*headings, chunk.chapter_or_section or "")
    editorial = any(_EDITORIAL_HEADING.match(_normalize_for_search(h)) for h in headings)
    # An imported byline can be the subject of a study instead of its writer.
    title = re.split(r"\s+[–—-]\s+", book.title or "", maxsplit=1)[0]
    study = re.match(r"^introducao ao estudo de (.+)$", _normalize_for_search(title))
    if study and _author_name_matches(study[1], chunk.chunk_author or book.canonical_author or book.author):
        return None, False
    if _hypothetical_belief(text, start):
        return None, False
    if not toc:
        # Some files have no outline. Their running header can include the author's name.
        head = _normalize_for_search(text[:min(start, 140)])
        editorial |= bool(re.match(r"^(?:\w+ ){0,5}(?:introducao|prefacio|apresentacao|nota do editor|teses caracteristicas)\b", head))
        editorial |= bool(re.search(r"^\s*notas\s*$", text[:start], re.I | re.M))
    lead = _normalize_for_search(text[max(0, start - 240):start], keep_numbers=True)
    # Numbered notes may be embedded in chapters. A verse number alone is not a note.
    if numbered_note_lead(lead):
        editorial = True
    opinion = _reported_opinion(text, start)
    if not opinion:
        if re.search(r"\b(?:dizia[m]?|afirmava[m]?|defendia[m]?|sustentava[m]?)(?: que)?$", lead):
            editorial = True
        if re.search(r"\b(?:doutrina|opiniao|tese|escola)\b.{0,160}\b"
                     r"(?:dizendo|afirmando|defendendo|sustentando) que$", lead):
            editorial = True
    if re.search(r"\b(?:adagio(?: teologico)?|segundo o autor)$", lead):
        editorial = True
    credit, denied = _speech(text, start)
    if denied or (not credit and re.search(r"\bcomo (?:diz|escreve) \w+(?: \w+){0,3}$", lead)):
        editorial = True
    # A quoted sentence in an editor's account of another author's position
    # is secondary evidence even when the edition bears that author's name.
    # A literal span starts after the quote, but a divergent sentence can
    # include the opening delimiter. Both have the same editorial context.
    opening = ('"', '“', '«')
    quoted = text[:start].rstrip().endswith(opening) or text.startswith(opening, start)
    if quoted and not credit and re.search(r"\b(?:para|segundo|conforme) (?:santo|santa|sao|sto|sta|papa) \w+\b", lead):
        editorial = True
    if not book.is_primary_source or editorial:
        return None, False
    # Retain the narrator for the explanation without crediting the reported claim.
    primary = opinion is None
    # Only a complete author heading may override an anthology's imported
    # metadata. A chapter about another writer is not an author credit.
    names = (chunk.chunk_author, book.canonical_author, book.author)
    anthology = any(_collective(n) or _is_work(n) for n in names)
    if toc and anthology:
        section_author = _registered_person(toc[0])
        if section_author:
            return section_author, primary
        if _is_work(toc[0]) and (_is_work(chunk.chunk_author) or _collective(chunk.chunk_author)):
            return None, primary
    for value in names:
        if value and not _collective(value) and not _is_work(value):
            return _canonical_name(value), primary
    return None, primary


def _page_transcriptions(db, chunk: Chunk) -> list[VerifiedPassageCandidate]:
    rows = db.query(VerifiedPassage).filter(
        VerifiedPassage.book_id == chunk.book_id,
        VerifiedPassage.book_file_id == chunk.book_file_id,
        VerifiedPassage.pdf_page == chunk.pdf_page,
    ).all()
    return [VerifiedPassageCandidate(row.text, row.language, row.verification_method) for row in rows]


def _authoritative_source_text(db, chunk: Chunk, query: str, candidate_text: str) -> tuple[str, str] | None:
    """Resolve the wording allowed to support a public verification result.

    OCR can nominate a page, but only native PDF text or a literal page
    transcription may be used to classify and quote a citation.
    """
    if (chunk.source_fidelity or "") in PUBLIC_SOURCE_FIDELITIES:
        # An approved chunk must not lend its status to unverified neighbors
        # that happened to be included in a broader search window.
        return chunk.text, chunk.source_fidelity

    if chunk.pdf_page is None:
        return None
    verified = select_verified_passage(candidate_text, query, _page_transcriptions(db, chunk))
    if verified is None:
        return None
    return verified.text, "verified_transcription"


def _greek_reading_notes(query: str, fragment: str) -> list[str]:
    """Describe only tightly aligned differences in a complete reviewed Greek clause."""
    if not re.search(r"[\u0370-\u03ff\u1f00-\u1fff]", query):
        return []
    left, right = (re.findall(r"\w+", normalize_literal(s)) for s in (query, fragment))
    if not 8 <= len(right) <= 48 or len(left) not in {len(right), len(right) + 1}:
        return []
    if any(not re.fullmatch(r"[\u0370-\u03ff\u1f00-\u1fff]+", w) for w in left + right):
        return []
    notes = []
    if len(left) > len(right):
        for i, (a, b) in enumerate(zip(left, right)):
            if a.casefold() != b.casefold():
                # Never drop a negation, number, or arbitrary inserted word.
                if not i or a.lower() != "τοῦ":
                    return []
                notes.append(f"A consulta acrescenta “{a}” antes de “{b}”.")
                left.pop(i)
                break
    if len(left) != len(right):
        return []
    for i, (a, b) in enumerate(zip(left, right)):
        if a.casefold() == b.casefold():
            continue
        if (i != len(right) - 1 or not a.endswith("ομαι") or not b.endswith("ωμαι")
                or a[:-4].casefold() != b[:-4].casefold() or len(a) < 7):
            return []
        notes.append(f"A consulta traz “{a}” e a edição traz “{b}”.")
    return notes


def _reviewed_comparison(
    query: str, passages: list[VerifiedPassageCandidate],
) -> tuple[str, Comparison] | None:
    """Prefer a literal attestation. A variant can only show a local conflict."""
    def literal_occurrence(text, span):
        # exact_span omits outer punctuation. Include it for the literal check
        # without letting a different occurrence authorize this excerpt.
        left, right = span
        while left and not text[left - 1].isalnum():
            left -= 1
        while right < len(text) and not text[right].isalnum():
            right += 1
        candidate = VerifiedPassageCandidate(text[left:right])
        return select_verified_passage(None, query, [candidate]) is not None

    difference = None
    for passage in passages:
        if passage.method != "visual_pdf":
            continue
        span = exact_span(query, passage.text, accept=literal_occurrence)
        if span:
            return passage.text, Comparison(exact_span=span, evidence_span=span)
        if _greek_reading_notes(query, passage.text):
            difference = passage.text, Comparison(
                conflict="greek_reading", evidence_span=(0, len(passage.text)),
            )
            continue
        match = compare(query, passage.text)
        if match.conflict and match.evidence_span:
            excerpt = passage.text[slice(*match.evidence_span)]
            if _comparable_difference(query, excerpt, match.conflict):
                difference = passage.text, match
    return difference


# Key by book, file and physical page. Digest of the default 72 dpi RGB render.
# None records a pending review and must never enable the OCR transcription.
_VISUAL_FRAGMENTS: dict[tuple[int, int, int], tuple[str, str, str | None]] = {
    # PG V, Ad Romanos IV, col. 689 A, after (54). Visually checked in PG005.pdf
    # at 600 dpi. Only the first clause, up to the comma before ἵνα, was reviewed.
    (1741, 3249, 351): (
        "PG005.pdf", "cab14cfde06c35cce8854c85011ec03f190e22e59a3b9357a55886b5cd06e3ea",
        "Σῖτός εἰμι Θεοῦ, καὶ δι’ ὀδόντων θηρίων ἀλήθωμαι",
    ),
}

_SCAN_METHODS = {"ocr", "scanned_audited", "visual_transcription"}


def _requires_transcription(chunk: Chunk) -> bool:
    return chunk.source_fidelity == "unverified_ocr" or (
        chunk.source_fidelity not in PUBLIC_SOURCE_FIDELITIES
        and getattr(chunk, "extraction_method", None) in _SCAN_METHODS
    )


def _includes_scan(db, chunk: Chunk, page: int) -> bool:
    # PDF location may move away from the hit and includes adjacent context.
    return db.query(Chunk.id).filter(
        Chunk.book_id == chunk.book_id,
        Chunk.book_file_id == chunk.book_file_id,
        Chunk.pdf_page.between(page - 1, page + 1),
        or_(Chunk.source_fidelity == "unverified_ocr", Chunk.extraction_method.in_(_SCAN_METHODS)),
    ).first() is not None


# Marcadores de linguagem acadêmica moderna que NÃO aparecem em traduções patrísticas
# autênticas. Lista conservadora: apenas termos que são anacrônicos de forma inequívoca.
# Não inclui palavras que podem aparecer em traduções legítimas (ex: "comunidade", "processo").
_MODERN_MARKERS_PT: frozenset[str] = frozenset({
    # Neologismos hermenêuticos / pós-modernos
    "reinterpretação", "ressignificação", "ressignificar", "ressignifica",
    "releitura", "desconstrução", "reapropriação", "reapropria",
    # Jargão acadêmico de teoria crítica
    "paradigmático", "paradigmaticamente", "epistemológico", "epistêmico",
    "contextualização", "contextualizar", "intertextualidade",
    "narratividade", "performatividade",
    # Fraseologia de estudos de recepção / história dos efeitos
    "reinterpreta", "ressignificam",
    # Marcadores de metalinguagem temporal anacrônica
    "posteriores",   # quase sempre em "intérpretes posteriores"
    "releituras",
})

# Bigramas modernos: pares de palavras que sozinhos já sinalizam prosa acadêmica
_MODERN_BIGRAMS_PT: tuple[str, ...] = (
    "intérpretes posteriores",
    "construção viva",
    "legado vivo",
    "participação ativa",
    "reinterpretação da tradição",
    "ativamente na construção",
    "cada comunidade participa",
    "hermenêutica do",
    "ao longo da história",   # em citações patrísticas é anacronismo narrativo
)


def _intrusion_score(query: str) -> float:
    """
    Detecta linguagem acadêmica moderna anacrônica em supostas citações patrísticas.
    Retorna 0.0–1.0:
      0.0 = nenhum marcador detectado
      > 0.0 = presença de termos ou bigramas inequivocamente modernos
    Fórmula: (tokens_marcados / tokens_significativos) + bonus por bigramas (cap em 1.0).
    Qualquer score > 0 em combinação com resultado positivo deve gerar downgrade.
    """
    import re
    q_lower = query.lower()

    # Verificar bigramas primeiro (peso maior — sinal mais forte)
    bigram_hits = sum(1 for b in _MODERN_BIGRAMS_PT if b in q_lower)

    # Verificar tokens individuais
    tokens = re.findall(r'\b\w{5,}\b', q_lower)
    if not tokens and bigram_hits == 0:
        return 0.0

    token_hits = sum(1 for t in tokens if t in _MODERN_MARKERS_PT)

    if not tokens:
        return min(1.0, bigram_hits * 0.4)

    return min(1.0, (token_hits / len(tokens)) + (bigram_hits * 0.25))


def _translation_fidelity(query: str, reference: str) -> str:
    match = compare(query, reference)
    if match.conflict:
        return "imprecisa"
    if match.exact_span:
        return "fiel"
    if not match.evidence_span:
        return "nao_encontrada"
    start, end = match.evidence_span
    source = _normalize_for_search(reference[start:end]).split()
    terms = {word for word in _normalize_for_search(query, keep_numbers=True).split() if len(word) >= 4}
    if not terms:
        return "nao_encontrada"
    coverage = len(terms.intersection(source)) / len(terms)
    # A high fraction of shared words cannot verify a qualification or omission.
    # Only the contiguous comparison above warrants a match to the translation.
    return "imprecisa" if coverage >= 0.4 else "nao_encontrada"


def _variant_analysis(
    *,
    exact_match: bool,
    ocr_similarity: float,
    lexical_anchor: float,
    translation_fidelity: str | None,
    status_code: str,
    known_paraphrase_score: float = 0.0,
) -> str | None:
    """Short, user-facing diagnosis of textual variation in the located evidence."""
    if status_code == "NAO_ENCONTRADA":
        return None
    if exact_match:
        return "A redação foi localizada na edição consultada."
    if translation_fidelity == "fiel":
        return "A formulação aparece na tradução disponível no acervo."
    if known_paraphrase_score >= 0.80:
        return "A edição contém uma variante. Use a redação da fonte para citar entre aspas."
    if lexical_anchor >= 0.45:
        return "Há palavras em comum com a passagem. Confira o sentido antes de usá-la como paráfrase."
    if translation_fidelity == "imprecisa":
        return "A formulação diverge da tradução disponível no acervo."
    return (
        "A semelhança temática é insuficiente para fundamentar uma citação textual."
    )


def _lexical_anchor(query: str, chunk_text: str, translation_text: str | None) -> float:
    """
    Fração de tokens significativos da query que aparecem no trecho fonte
    (texto original + tradução PT, se disponível).
    Alta ancoragem: a citação tem base lexical real no texto encontrado.
    Baixa ancoragem: a citação introduz vocabulário ausente da fonte — sinal
    de similaridade temática sem correspondência textual (frase falsa/paráfrase livre).
    """
    import re
    STOP = {
        "de", "do", "da", "dos", "das", "que", "em", "no", "na", "nos", "nas",
        "um", "uma", "o", "a", "os", "as", "e", "é", "ao", "aos", "por", "para",
        "com", "se", "não", "mas", "ou", "isto", "este", "esta", "esse", "essa",
        "seu", "sua", "seus", "suas", "todo", "toda", "todos", "todas", "também",
        "foi", "são", "ser", "ter", "mais", "quando", "como", "bem", "já", "isso",
        "ela", "ele", "eles", "elas", "nela", "nele", "dele", "dela",
        # Latim
        "et", "in", "est", "ut", "ad", "non", "ex", "cum", "per", "qui", "quod",
    }

    def tokenize(text: str) -> set[str]:
        tokens = re.findall(r'\b\w{4,}\b', text.lower())
        return {t for t in tokens if t not in STOP}

    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0

    source = tokenize(chunk_text)
    trans = tokenize(translation_text) if translation_text else set()
    all_source = source | trans
    ratio = len(q_tokens & all_source) / len(q_tokens)
    # Frases curtas/aforísticas ficam perigosas: dois ou três termos em comum
    # podem significar apenas proximidade temática. Sem correspondência literal,
    # não devem passar como paráfrase localizada.
    if len(q_tokens) < 4:
        return min(ratio, 0.50)

    return ratio


# ─── PDF directory + path resolution ─────────────────────────────────────────

_ENABLE_PDF_PAGE_SCAN = os.environ.get("VERIFIER_ENABLE_PDF_PAGE_SCAN", "1").lower() not in {
    "0",
    "false",
    "no",
}
# Default 0 = sem limite. O comportamento esperado do Vera.Fidei e tentar localizar
# a pagina real em todo PDF vinculado, como era antes, mas usando PyMuPDF/cache.
_PDF_PAGE_SCAN_MAX_BYTES = int(os.environ.get("VERIFIER_PDF_PAGE_SCAN_MAX_BYTES", "0"))
_ALWAYS_RUN_SEMANTIC = os.environ.get("VERIFIER_ALWAYS_RUN_SEMANTIC", "").lower() in {
    "1",
    "true",
    "yes",
}
_SEMANTIC_FALLBACK_TIMEOUT = float(os.environ.get("VERIFIER_SEMANTIC_FALLBACK_TIMEOUT", "8"))


# A traditional wording is only a search hint. Both sides must be attested
# variants of the same proposition, without a new clause added to the request.
_MAXIM_VARIANTS = (
    ("ninguem pode amar algo totalmente desconhecido", "ninguem ama o desconhecido",
     "nao se ama o que nao se conhece", "nao se ama aquilo que nao se conhece",
     "somente se pode amar o que se conhece", "ninguem ama o que desconhece totalmente",
     "nao se ama o que e absolutamente desconhecido"),
    ("ama e faze o que quiseres", "ama e faze o que queres", "ama e faz o que queres",
     "ama e faz o que quiseres", "amai e fazei o que quiserdes",
     "ama et fac quod vis", "dilige et quod vis fac"),
    ("inquietum est cor nostrum donec requiescat in te",
     "cor nostrum inquietum est donec requiescat in te",
     "nosso coracao esta inquieto ate que repouse em ti",
     "inquieto esta o nosso coracao enquanto nao repousa em ti",
     "nosso coracao e inquieto enquanto nao repousa em ti"),
)


def _maxim_variants(query: str, attributed_to: str) -> tuple[str, ...]:
    if not _author_name_matches(attributed_to, "Santo Agostinho de Hipona"):
        return ()
    normalized = _normalize_for_search(query, keep_numbers=True)
    for variants in _MAXIM_VARIANTS:
        if normalized in variants:
            return tuple(v for v in variants if v != normalized)
    return ()


_NOTE_LOCATOR = r"\d{1,4}\s*[,.:]\s*\d{1,4}"
_NOTE_REFERENCE = re.compile(
    rf"\s*(?:\((?:[A-Za-zÀ-ÿ]{{1,10}}\.\s*){{2,6}}{_NOTE_LOCATOR}\)"
    rf"|de\s+In\s+(?:[^\W\d_]{{2,32}}\s+){{1,6}}{_NOTE_LOCATOR})\.(?=\s|$)"
)


def _ends_before_note_reference(before: str, after: str) -> bool:
    """A complete quotation may be followed by a title and a numbered reference."""
    closing = {"“": "”", "«": "»", '"': '"'}.get(before.rstrip()[-1:])
    tail = after.lstrip()
    return bool(closing and tail.startswith(closing) and _NOTE_REFERENCE.match(tail, 1))


def _maxim_span(query: str, attributed_to: str, text: str) -> tuple[int, int] | None:
    for variant in _maxim_variants(query, attributed_to):
        if span := exact_span(variant, text, accept=supported_context):
            return span
    return None


def _reviewed_parallel(query, author, passages):
    """Only for a secondary hint. Never turn a folded match into a literal reading."""
    for passage in passages:
        if passage.method != "visual_pdf":
            continue
        text = passage.text
        span = exact_span(query, text, accept=supported_context) or _maxim_span(query, author, text)
        if span:
            return text, Comparison(evidence_span=span)
    return None


def _comparable_difference(query: str, excerpt: str, conflict: str) -> bool:
    """A disagreement requires an identifiable parallel, even on a real PDF page."""
    requested = _normalize_for_search(query, keep_numbers=True)
    original = _normalize_for_search(excerpt, keep_numbers=True)
    if not requested:
        return False
    if conflict == "word_boundary":
        return requested in original
    if conflict == "greek_reading":
        return bool(_greek_reading_notes(query, excerpt))
    if conflict in {"wording", "contrast"}:
        # These differences require a contiguous parallel in compare().
        return True
    if conflict == "negation" and imperative_contrast(requested.split(), original.split()):
        return True
    if conflict == "order":
        # Two nouns in a different order may just be a stylistic inversion.
        terms = [w for w in requested.split() if len(w) >= 3 and w not in {"para", "que", "com"}]
        return len(content_terms(terms)) >= 3 and set(terms) <= set(original.split())

    def skeleton(value):
        if conflict == "number":
            return " ".join(w for w in value.split() if quantity(w) is None)
        value = re.sub(r"\bnenhum(a?)\b", r"um\1", value)
        value = re.sub(r"\b(nao|nunca|nem|jamais|ninguem|non|ne|nemo|not|never|ja)\b", " ", value)
        return " ".join(value.split())

    words = skeleton(requested)
    return bool(words and f" {words} " in f" {skeleton(original)} ")


def _wording_similarity(query: str, evidence: str) -> float:
    """Require a coherent passage, not a bag of words from different paragraphs."""
    words = _normalize_for_search(query, keep_numbers=True).split()
    source = _normalize_for_search(evidence).split()
    if not words or not source:
        return 0.0
    supplied = set(source)
    # Extra content words, especially after a genuine maxim, need evidence.
    if any(w not in supplied and (w.isdecimal() or len(w) >= 4) for w in words):
        return 0.0
    return SequenceMatcher(None, words, source, autojunk=False).ratio()


def _extract_matching_excerpt(query: str, chunk_text: str) -> str:
    span = compare(query, chunk_text).evidence_span
    if not span:
        return chunk_text[:500].strip()
    start, end = span
    return chunk_text[start:end].strip()


def _adjacent(left: Chunk, right: Chunk) -> bool:
    if not (left.text or "").strip() or not (right.text or "").strip():
        return False
    if left.sequence_index is None or right.sequence_index is None:
        if left.sequence_index != right.sequence_index or right.id != left.id + 1:
            return False
    elif right.sequence_index != left.sequence_index + 1:
        return False
    return (left.pdf_page is None or right.pdf_page is None
            or right.pdf_page - left.pdf_page in {0, 1})


def _same_attribution(left: Chunk, right: Chunk) -> bool:
    a, b = left.chunk_author, right.chunk_author
    if a and b and a != b and not _author_name_matches(a, b):
        return False
    sections = [_normalize_for_search(row.chapter_or_section or "", keep_numbers=True)
                for row in (left, right)]
    return bool(_EDITORIAL_HEADING.match(sections[0])) == bool(_EDITORIAL_HEADING.match(sections[1]))


def _chunk_window_text(db, chunk: Chunk, before: int = 1, after: int = 2, *,
                       owners=None, detached=None) -> str:
    index = Chunk.sequence_index if chunk.sequence_index is not None else Chunk.id
    current = chunk.sequence_index if chunk.sequence_index is not None else chunk.id
    same_file = db.query(Chunk).filter(
        Chunk.book_id == chunk.book_id, Chunk.book_file_id == chunk.book_file_id,
    )
    previous = same_file.filter(index < current).order_by(index.desc()).limit(before).all()
    following = same_file.filter(index > current).order_by(index.asc()).limit(after).all()
    # Stop at the scan boundary. Removing a middle chunk and joining both
    # sides could manufacture a continuous quotation or omit a negation.
    for neighbors in (previous, following):
        last = chunk
        for i, item in enumerate(neighbors):
            left, right = (item, last) if neighbors is previous else (last, item)
            if _requires_transcription(item) or not _adjacent(left, right):
                if detached is not None:
                    for other in neighbors[i:]:
                        if _requires_transcription(other):
                            break
                        detached.append(other)
                del neighbors[i:]
                break
            last = item
    parts = []
    offset = 0
    for item in [*reversed(previous), chunk, *following]:
        if not item.text:
            continue
        if owners is not None:
            owners.append((offset, offset + len(item.text), item))
        parts.append(item.text)
        offset += len(item.text) + 1
    return "\n".join(parts)


def _is_exact_text_match(query: str, candidate_text: str) -> bool:
    return exact_span(query, candidate_text) is not None


@dataclass
class _Evidence:
    chunk: Chunk
    book: Book
    source_file: BookFile | None
    text: str
    span: tuple[int, int]
    page: int | None
    toc: tuple[str, ...]
    exact: bool
    conflict: str | None
    translation: Translation | None
    fidelity: str | None
    author: str | None
    primary: bool
    author_match: bool
    score: float
    known: str | None
    similarity: float
    anchor: float
    confirmed_page: bool
    credit: str | None = None
    text_basis: str = "source_text"

    @property
    def excerpt(self):
        return " ".join(self.text[slice(*self.span)].split())

    def rank(self):
        attributed = self.author_match and self.primary
        if self.exact:
            priority = 7 if attributed else 5
        elif self.fidelity == "fiel" and attributed and not self.conflict:
            priority = 6
        elif self.conflict:
            priority = 4
        elif self.known:
            priority = 3 if attributed else 1
        elif self.similarity >= .75 and attributed:
            priority = 2
        else:
            priority = 1 if self.fidelity == "imprecisa" else 0
        if priority and self.text_basis == "unverified_index":
            priority = 0.5
        return priority, bool(self.credit), self.confirmed_page, self.anchor, self.similarity, self.score, -self.chunk.id


def _locate(source_file, query: str, excerpt: str, page: int | None, allow_scan: bool = False, *, accept=None):
    if not source_file or not source_file.stored_path:
        return None
    try:
        storage = get_pdf_storage()
        path = storage.resolve_local_path(source_file.stored_path)
        if not path and source_file.stored_path.startswith("gdrive://"):
            path = storage._local_mirror_for_gdrive(source_file.stored_path, source_file.original_filename)
        if not path and allow_scan:
            path = storage.resolve_for_processing(source_file.stored_path)
        if not path or (_PDF_PAGE_SCAN_MAX_BYTES > 0 and os.stat(path).st_size > _PDF_PAGE_SCAN_MAX_BYTES):
            return None
        return locate_passage(path, query, excerpt, page, allow_full_scan=allow_scan, accept=accept)
    except (OSError, RuntimeError, ValueError):
        _log.warning("Failed to resolve PDF for citation, file %s", source_file.id, exc_info=True)
        return None


_DIFFERENCES = {
    "contrast": "A frase troca os termos afirmados e negados no trecho da fonte.",
    "wording": "A redação difere em um termo do trecho localizado. Confira se a substituição preserva o sentido.",
    "number": "A quantidade informada difere da quantidade no trecho localizado.",
    "negation": "Há uma diferença de negação que altera o sentido da frase.",
    "word_boundary": "O recorte corta uma palavra da fonte e altera o texto.",
    "order": "A ordem das palavras mudou e pode inverter quem pratica a ação.",
}


def _difference_detail(query: str, excerpt: str, conflict: str) -> str:
    """Name a local edit only when its direction is unambiguous."""
    if conflict == "greek_reading":
        return " ".join(_greek_reading_notes(query, excerpt))
    description = _DIFFERENCES[conflict]
    if conflict not in {"negation", "number", "wording"}:
        return description
    submitted, printed = (re.findall(r"\w+", t) for t in (query, excerpt))
    if max(len(submitted), len(printed)) > 128:
        return description
    def keys(words):
        return [_normalize_for_search(w, keep_numbers=True) for w in words]

    operations = SequenceMatcher(None, keys(submitted), keys(printed), autojunk=False).get_opcodes()
    edits = [(submitted[i:j], printed[k:l]) for op, i, j, k, l in operations if op != "equal"]
    if conflict == "negation":
        negators = {"nao", "non", "nem", "nunca", "jamais", "not", "never", "ne", "nemo", "ninguem"}
        changes = [(old, new) for old, new in edits if negators.intersection(keys(old + new))]
        if len(changes) == 1:
            old, new = changes[0]
            if len(old) + len(new) == 1:
                return description + (f" A consulta omite “{new[0]}”, presente na fonte."
                                      if new else f" A consulta acrescenta “{old[0]}” à fonte.")
        return description
    if conflict == "number":
        edits = [(a, b) for a, b in edits if any(quantity(w) is not None for w in keys(a + b))]
    if len(edits) == 1:
        old, new = edits[0]
        if 0 < len(old) <= 2 and 0 < len(new) <= 2 and max(map(len, old + new)) <= 48:
            description += f" A consulta traz “{' '.join(old)}” e a fonte traz “{' '.join(new)}”."
    return description


def _not_found() -> VerifyCitationResponse:
    return VerifyCitationResponse(
        status_code="NAO_ENCONTRADA", label="Não encontrada", confidence="Nenhuma",
        explanation="Não foi localizada uma passagem que sustente essa formulação no acervo consultado.",
    )


class VerificationService:
    def __init__(self) -> None:
        init_db()
        self.text_search = TextSearchClient()
        self.semantic_search = SemanticSearchClient()
        self.scorer = CombinedScorer()
        self.classifier = DeterministicClassifier()
        self.explainer = ResultExplainer()
        self._seed_demo_if_needed()

    def _seed_demo_if_needed(self) -> None:
        with SessionLocal() as db:
            if db.query(Book).count() > 0:
                # Backfill: classificar livros sem library_section
                unclassified = db.query(Book).filter(Book.library_section.is_(None)).all()
                if unclassified:
                    for b in unclassified:
                        section, tradition, doctype = classify_book(
                            b.collection, b.language, b.is_primary_source
                        )
                        b.library_section = section
                        b.patristic_tradition = tradition
                        b.document_type = doctype
                    db.commit()

                # Backfill canonical_author/canonical_title no seed (único livro, sem risco)
                uncanonical = db.query(Book).filter(Book.canonical_author.is_(None)).all()
                if uncanonical:
                    for b in uncanonical:
                        detected_author, _ = detect_author(b.title)
                        b.canonical_author = detected_author if detected_author else b.author
                        b.canonical_title = (
                            detect_canonical_title(b.title) if detected_author else b.title
                        )
                    db.commit()

                es_count = self.text_search.es.count(index="vera_fidei_chunks").get("count", 0)
                # Public queries use the crash-safe flat index when the legacy
                # Chroma fallback is disabled. In that mode Chroma is kept
                # deliberately unopened at startup, so it must not trigger a
                # full historical reindex (or crash on ``None``).
                chroma_count = (
                    self.semantic_search.delta_collection.count()
                    if self.semantic_search.delta_collection is not None
                    else 1
                )

                # Garantir que ES e ChromaDB estão indexados
                if es_count == 0 or chroma_count == 0:
                    chunks = db.query(Chunk).all()
                    for chunk in chunks:
                        book = db.get(Book, chunk.book_id)
                        translation_pt = db.query(Translation).filter(
                            Translation.chunk_id == chunk.id,
                            Translation.language == "pt",
                        ).first()
                        doc = self._build_doc(chunk, book, translation_pt)
                        if es_count == 0:
                            self.text_search.index_chunk(chunk.id, doc)
                        if chroma_count == 0:
                            self.semantic_search.index_chunk(chunk.id, chunk.text, {
                                "author": book.author,
                                "work_title": book.title,
                            }, language=_normalize_lang(book.language))
                            if translation_pt:
                                self.semantic_search.index_translation(chunk.id, translation_pt.text, {
                                    "author": book.author,
                                    "work_title": book.title,
                                }, language=_normalize_lang(translation_pt.language))

                # Limpeza: remover traduções-seed do Cipriano indevidamente
                # atribuídas a chunks de outros autores pelo backfill anterior.
                seed_prefix = "Não pode já ter Deus por Pai quem não tem a Igreja"
                wrong = (
                    db.query(Translation)
                    .join(Chunk, Translation.chunk_id == Chunk.id)
                    .join(Book, Chunk.book_id == Book.id)
                    .filter(
                        Translation.text.like(f"{seed_prefix}%"),
                        ~Book.author.ilike("%Cipriano%"),
                    )
                    .all()
                )
                if wrong:
                    for t in wrong:
                        db.delete(t)
                    db.commit()

                return

            # Seed inicial: livro + chunk + tradução PT
            seed_title = "De Unitate Ecclesiae"
            seed_author = "São Cipriano de Cartago"
            _detected, _ = detect_author(seed_title)
            book = Book(
                collection="PL",
                title=seed_title,
                author=seed_author,
                language="Latim",
                edition_label="Migne PL — edição 1844",
                source_label="Archive.org",
                library_section="patristica",
                patristic_tradition="latina",
                document_type=None,
                canonical_author=_detected if _detected else seed_author,
                canonical_title=detect_canonical_title(seed_title) if _detected else seed_title,
            )
            db.add(book)
            db.flush()
            book_file = BookFile(
                book_id=book.id,
                original_filename="migne_pl_vol4.pdf",
                stored_path="pdfs/migne_pl_vol4.pdf",
                volume_number=4,
            )
            db.add(book_file)
            db.flush()
            chunk = Chunk(
                book_id=book.id,
                book_file_id=book_file.id,
                chapter_or_section="Cap. 6",
                text="Habere jam non potest Deum patrem, qui Ecclesiam non habet matrem. Si potuit evadere quisquam qui extra arcam Noe fuit, et qui extra Ecclesiam foris fuerit evadit.",
                volume=4,
                column_start=503,
                column_end=503,
                pdf_page=256,
                char_offset_start=0,
                char_offset_end=120,
                visual_anchor="col503",
                sequence_index=0,
                extraction_method="seed_verified",
                source_fidelity="verified",
            )
            db.add(chunk)
            db.flush()

            translation_pt = self._seed_pt_translation(db, chunk)
            db.commit()
            db.refresh(chunk)
            db.refresh(book)
            db.refresh(translation_pt)

            # Capturar valores antes da sessão fechar
            chunk_id = chunk.id
            chunk_text = chunk.text
            book_author = book.author
            book_title = book.title
            translation_text = translation_pt.text
            doc = self._build_doc(chunk, book, translation_pt)

        self.text_search.index_chunk(chunk_id, doc)
        self.semantic_search.index_chunk(chunk_id, chunk_text, {
            "author": book_author,
            "work_title": book_title,
        }, language=doc.get("language", "la"))
        self.semantic_search.index_translation(chunk_id, translation_text, {
            "author": book_author,
            "work_title": book_title,
        }, language="pt")

    def _seed_pt_translation(self, db, chunk: Chunk) -> Translation:
        translation = Translation(
            chunk_id=chunk.id,
            language="pt",
            text="Não pode já ter Deus por Pai quem não tem a Igreja por Mãe. Se pôde escapar quem estava fora da arca de Noé, escapará também quem estiver fora da Igreja.",
            translator=None,
            edition_label="Tradução litúrgica tradicional",
        )
        db.add(translation)
        return translation

    def _build_doc(self, chunk: Chunk, book: Book, translation_pt) -> dict:
        doc = {
            "text": chunk.text,
            "author": book.author,
            "work_title": book.title,
            "collection": book.collection,
            "volume": chunk.volume,
            "column_start": chunk.column_start,
            "language": _normalize_lang(book.language),
            "pdf_page": chunk.pdf_page,
            "edition_label": book.edition_label,
            "chapter_or_section": chunk.chapter_or_section,
            "char_offset_start": chunk.char_offset_start,
            "char_offset_end": chunk.char_offset_end,
            "extraction_method": chunk.extraction_method,
            "source_fidelity": chunk.source_fidelity,
            "fidelity_score": chunk.fidelity_score,
            "is_quotable": (chunk.source_fidelity or "") in PUBLIC_SOURCE_FIDELITIES,
        }
        if translation_pt:
            doc["translation_text"] = translation_pt.text
            doc["translation_language"] = _normalize_lang(translation_pt.language)
        return doc

    @staticmethod
    def _reviewed_page_text(chunk: Chunk, quote: str) -> str | None:
        entry = _VISUAL_FRAGMENTS.get((chunk.book_id, chunk.book_file_id, chunk.pdf_page))
        if not entry:
            return None
        filename, digest, fragment = entry
        if not fragment:
            return None
        file = chunk.source_file
        if (not file or file.book_id != chunk.book_id or file.id != chunk.book_file_id
                or file.original_filename != filename or not file.stored_path):
            return None
        if not _reviewed_comparison(quote, [VerifiedPassageCandidate(fragment)]):
            return None
        try:
            storage = get_pdf_storage()
            path = storage.resolve_local_path(file.stored_path)
            if not path and file.stored_path.startswith("gdrive://"):
                path = storage._local_mirror_for_gdrive(file.stored_path, filename)
            if not path or not os.path.isfile(path):
                return None
            with pymupdf.open(path) as pdf:
                if not 1 <= chunk.pdf_page <= len(pdf):
                    return None
                pixels = pdf[chunk.pdf_page - 1].get_pixmap().samples
                if hashlib.sha256(pixels).hexdigest() == digest:
                    return fragment
        except (OSError, RuntimeError, ValueError):
            _log.warning("Cannot validate reviewed fragment in PDF %s", file.id)
        return None

    def _candidate(self, db, payload, language, chunk, text_score, semantic_score, *,
                   scan=False, parallel_only=False):
        book = db.get(Book, chunk.book_id)
        if not book:
            return None
        query = payload.quote
        source_file = db.get(BookFile, chunk.book_file_id) if chunk.book_file_id else None
        if source_file and source_file.book_id != book.id:
            return None
        owners = []
        known = None
        reviewed = _requires_transcription(chunk)
        if reviewed:
            if not source_file or not chunk.pdf_page or chunk.pdf_page < 1:
                return None
            passages = _page_transcriptions(db, chunk)
            checked = _reviewed_comparison(query, passages)
            if not checked:
                fallback = self._reviewed_page_text(chunk, query)
                if fallback:
                    checked = _reviewed_comparison(query, [VerifiedPassageCandidate(fallback)])
            if not checked and parallel_only and language == "pt":
                checked = _reviewed_parallel(query, payload.attributed_to, passages)
                known = "parallel"
            if not checked:
                return None
            text, match = checked
        else:
            detached = []
            text = _chunk_window_text(db, chunk, before=4, after=5, owners=owners, detached=detached)
            match = compare(query, text)
            # An edition can skip an illustration or a blank page. A whole
            # quotation beyond that gap may nominate a separate window, never
            # supply part of this one. Restore its own speaker and negations.
            if not match.exact_span and not match.conflict:
                other = next((row for row in detached if exact_span(query, row.text or "")), None)
                if other is not None:
                    chunk, owners = other, []
                    text = _chunk_window_text(db, chunk, before=4, after=5, owners=owners)
                    match = compare(query, text)
        span = match.exact_span
        if not span and not reviewed:
            if span := numeric_span(query, text):
                known = "number"
            elif span := _maxim_span(query, payload.attributed_to, text):
                known = "maxim"
            elif span := inversion_span(query, text):
                known = "inversion"
            elif (wording := inverted_wording(query)) and (
                span := exact_span(wording, text, accept=_reported_inversion_context)
            ):
                known = "inversion"
            elif call := call_span(query, text):
                span, changed = call
                known = "changed_quantity" if changed else "call"
        span = span or match.evidence_span
        contributing = [row for left, right, row in owners if span and left < span[1] and right > span[0]]
        if contributing:
            chunk = contributing[0]
            # The match may be entirely in a neighboring author's chapter.
            # Do not join voices or let a nearby credit leak into its context.
            if any(not _same_attribution(chunk, row) for row in contributing[1:]):
                return None
            left, right = 0, len(text)
            for begin, end, row in owners:
                if not _same_attribution(chunk, row):
                    if end <= span[0]:
                        left = end
                    elif begin >= span[1]:
                        right = begin
                        break
            if left or right != len(text):
                text = text[left:right]
                span = span[0] - left, span[1] - left
        translation = db.query(Translation).filter(
            Translation.chunk_id == chunk.id, Translation.language == "pt",
        ).first() if not reviewed and len(contributing) <= 1 else None
        fidelity = None
        if translation and language in TRANSLATION_LANGS:
            fidelity = _translation_fidelity(query, translation.text)
        if not span and fidelity not in {"fiel", "imprecisa"}:
            return None
        if not span:
            text = chunk.text or ""
            span = (0, len(text))
        if not text.strip():
            return None
        exact = bool(match.exact_span)
        conflict = None if known else match.conflict
        page, toc = chunk.pdf_page, ()
        excerpt = text[slice(*span)]
        # A small local window is enough for most hits. Only expand the best
        # candidate, never fetch five remote editions for a single lookup.
        # Find the attested wording on the page. Its literal presence there
        # does not turn the user's different wording into an exact quotation.
        accept = None
        if known == "inversion" and _reported_opinion(text, span[0]):
            # Relocating a report must not silently turn it into a direct assertion.
            accept = _reported_inversion_context
        elif known:
            accept = {"inversion": assertion_context, "number": numeric_context}.get(known, supported_context)
        located = None
        # Legacy audits did not guarantee page boundaries or superscript order.
        # Check nearby PDF pages without fetching files or replacing a visual transcription.
        legacy = chunk.source_fidelity == "verified" and getattr(chunk, "extraction_method", None) == "legacy_audited"
        if not reviewed and (chunk.source_fidelity != "verified" or legacy):
            located = _locate(source_file, excerpt if known else query, excerpt, page,
                              allow_scan=scan and not legacy, accept=accept)
            if located and _includes_scan(db, chunk, located.page):
                located = None
        if located:
            if known and not located.exact:
                return None
            text, span, page, toc = located.text, located.span, located.page, located.toc
            exact, conflict = located.exact and not known, located.conflict
            excerpt = text[slice(*span)]
            if not exact and not conflict and not known:
                conflict = compare(query, excerpt).conflict
            if page != chunk.pdf_page:
                translation, fidelity = None, None
        # A loosely related sentence with a number or negation is not a
        # counterexample. Require shared words from the same passage.
        if conflict and not _comparable_difference(query, excerpt, conflict):
            return None
        if not exact and translation and fidelity == "imprecisa":
            translated = compare(query, translation.text)
            if translated.conflict and translated.evidence_span:
                parallel = translation.text[slice(*translated.evidence_span)]
                if _comparable_difference(query, parallel, translated.conflict):
                    conflict = conflict or translated.conflict
        catena = bool(re.search(r"\bcatena aurea\b", _normalize_for_search(book.title or "")))
        if catena:
            if not (exact or known or conflict):
                return None
            section = _catena_section(text, span)
            if not section:
                return None
            text, span, commentator = section
            # A chunk-wide translation can include a different speaker.
            translation, fidelity = None, None
        if accept and not accept(text, span):
            return None
        author, primary = _provenance(book, chunk, text, span[0], toc, page=page)
        credit = _speech(text, span[0])[0] if primary else None
        if catena:
            credit = commentator if primary and not credit else None
            author = book.canonical_author or book.author
            primary = False
        elif credit:
            primary = False
        author_match = _author_name_matches(payload.attributed_to, author)
        if known == "changed_quantity":
            if not primary or not author_match:
                return None
            conflict = "number"
        score = self.scorer.combine(text_score, semantic_score, author_match)
        anchor = _lexical_anchor(query, excerpt, translation.text if translation and fidelity == "fiel" else None)
        similarity = 1.0 if exact else _wording_similarity(query, excerpt)
        if reviewed or (chunk.source_fidelity == "verified"
                        and getattr(chunk, "extraction_method", None) == "visual_transcription"):
            basis = "visual_transcription"
        elif located:
            basis = "pdf_text"
        elif all(row.source_fidelity in PUBLIC_SOURCE_FIDELITIES for row in contributing or [chunk]):
            basis = "source_text"
        else:
            basis = "unverified_index"
        return _Evidence(
            chunk, book, source_file, text, span, page, toc, exact, conflict,
            translation, fidelity, author, primary, author_match, score,
            known,
            similarity, anchor, reviewed or bool(located), credit, basis,
        )

    @staticmethod
    def _scan_hint(quote, seen):
        """Use significant words only to point to a scan, never to quote it."""
        terms = [word for word in _normalize_for_search(quote).split() if len(word) >= 4]
        if len(set(terms)) < 4 or len(terms) > 32 or not seen:
            return None
        best = None
        with SessionLocal() as db:
            rows = db.query(Chunk, Book).join(Book, Book.id == Chunk.book_id).join(
                BookFile, (BookFile.id == Chunk.book_file_id) & (BookFile.book_id == Book.id),
            ).filter(Chunk.id.in_(seen), Chunk.pdf_page > 0, Chunk.source_fidelity == "unverified_ocr")
            for chunk, book in rows:
                tokens = _normalize_for_search(chunk.text or "").split()
                # Reject isolated keywords spread throughout a long page.
                blocks = SequenceMatcher(None, terms, tokens, autojunk=False).get_matching_blocks()
                matches = [b for b in blocks if b.size]
                count = sum(b.size for b in matches)
                if count < 4 or count * 4 < len(terms) * 3:
                    continue
                if matches[-1].b + matches[-1].size - matches[0].b > 3 * len(terms):
                    continue
                candidate = (count, -chunk.id, book.title, chunk.pdf_page)
                if not best or candidate > best:
                    best = candidate
        if best:
            return (f"O reconhecimento automático (OCR) sugere conferir {best[2]}, página {best[3]} "
                    "do PDF. Sem uma transcrição revisada que sustente a consulta, "
                    "a redação e a autoria permanecem sem confirmação.")
        return None

    @staticmethod
    def _with_related_passage(result, parallel, kind, explanation):
        # Keep the source of a parallel out of the fields used to cite or export a match.
        ref = parallel.reference
        related = None
        if parallel.work and parallel.matched_excerpt and ref:
            related = RelatedPassage(
                kind=kind, work=parallel.work, excerpt=parallel.matched_excerpt,
                pdf_file_id=ref.pdf_file_id, pdf_page=ref.pdf_page,
            )
        return result.model_copy(update={"explanation": explanation, "related_passage": related})

    def _commentary_hint(self, payload, language, result):
        """An omitted possessive can locate context, never supply a missing subject."""
        clause = re.fullmatch(
            r"(?:(?:o|a) \w+ n[aã]o )?(\w{4,}) (a|o) (\w{4,})[.!]?",
            " ".join(payload.quote.casefold().split()),
        )
        # Short Portuguese fragments without accents can be detected as Catalan.
        # Only the optional Portuguese hint may override an uncertain detection.
        possible_pt = language == "ca" and not payload.language and payload.quote.isascii()
        if not clause or (language not in {"pt", "unknown"} and not possible_pt):
            return None
        possessive = "sua" if clause[2] == "a" else "seu"
        wording = f"não {clause[1]} {clause[2]} {possessive} {clause[3]}"
        try:
            hits = self.text_search.search(wording, attributed_to=payload.attributed_to, limit=6,
                                           query_language="pt", raise_on_error=True, phrase_only=True)
        except AcervoSearchUnavailable:
            return None
        if not hits:
            return None
        parallel = self._evaluate(payload.model_copy(update={"quote": wording}), "pt",
                                  {h.chunk_id: h.score for h in hits}, {}, parallel_only=True)
        ref = parallel.reference
        if (parallel.status_code != "CITADA_POR_OUTRO_AUTOR" or not ref or not ref.pdf_page
                or not parallel.matched_excerpt
                or _normalize_for_search(parallel.matched_excerpt, keep_numbers=True)
                != _normalize_for_search(wording, keep_numbers=True)
                or not parallel.context_before or not payload.attributed_to):
            return None
        return self._with_related_passage(
            result, parallel, "context",
            f"Em {parallel.work}, p. {ref.pdf_page} do PDF, o trecho atribuído a "
            f"{payload.attributed_to} inclui “{parallel.matched_excerpt}”. "
            "Confira o sujeito, a negação e o possessivo no contexto. Esse paralelo não "
            "confirma a formulação consultada nem sua autoria.",
        )

    def _diagnose_missing(self, payload, language, result, *, seen=()):
        """Try one bounded parallel after the full query has exhausted all searches."""
        words = list(re.finditer(r"\w+", payload.quote))
        if len(words) in {3, 6} and (hint := self._commentary_hint(payload, language, result)):
            return hint
        if len(words) <= 4:
            return result.model_copy(update={"explanation": (
                "O fragmento é curto e não foi confirmado. Inclua mais contexto, como o sujeito, "
                "uma possível negação e a frase anterior ou seguinte."
            )})
        if re.search(r"[\u0370-\u03ff\u1f00-\u1fff]", payload.quote):
            if warning := self._scan_hint(payload.quote, seen):
                return result.model_copy(update={"explanation": warning})

        # This impersonal construction preserves the object and the second negation.
        # Only a complete, attested negative clause can contradict the submitted one.
        modal = re.fullmatch(r"podemos (\w+[aei]r) o que n[aã]o (\w+e)mos[.!]?",
                             " ".join(payload.quote.casefold().split()))
        if modal:
            phrase = f"não se pode {modal[1]} o que não se {modal[2]}"
            # The negation may end one page while the predicate starts the next.
            hint = phrase.removeprefix("não se ")
        elif 8 <= len(words) <= 64:
            # Prefer a complete maxim over an arbitrary cut in a longer sentence.
            length = min(7, len(words) - 2)
            phrase = payload.quote[:words[length - 1].end()]
            hint = phrase
            for i in range(5, min(13, len(words))):
                prefix = payload.quote[:words[i - 1].end()]
                if _maxim_variants(prefix, payload.attributed_to):
                    phrase, length = prefix, i
                    # Search the preferred spelling in this maxim's family.
                    normalized = _normalize_for_search(prefix, keep_numbers=True)
                    hint = next(group[0] for group in _MAXIM_VARIANTS if normalized in group)
                    break
        else:
            return result.model_copy(update={"explanation": (
                "A formulação completa não foi confirmada. Confira o sujeito e as negações "
                "ou inclua o contexto da passagem. A busca não prova que a frase inexista."
            )})

        try:
            hits = self.text_search.search(hint, attributed_to=payload.attributed_to, limit=6,
                                           query_language=language, raise_on_error=True, phrase_only=True)
        except AcervoSearchUnavailable:
            # The optional diagnostic must not replace a completed verification.
            return result
        if not hits:
            return result
        parallel = self._evaluate(payload.model_copy(update={"quote": phrase}), language,
                                  {h.chunk_id: h.score for h in hits}, {}, parallel_only=not modal)
        excerpt, ref = parallel.matched_excerpt, parallel.reference
        if not excerpt or not ref or parallel.status_code == "TEXTO_DIVERGENTE":
            return result
        # A clipped qualification, a question or a continued sentence is inconclusive.
        after = parallel.context_after or ""
        boundary = re.match(r'^[\s”"»]*(?:$|[.!;](?![.?]))', after)
        coordinated = modal and re.match(r"^ou aquilo em que não se \w+[.;!]", after, re.I)
        cited_note = (not modal and ref.is_primary_source is False
                      and _ends_before_note_reference(parallel.context_before or "", after))
        if not boundary and not coordinated and not cited_note:
            return result
        lead = (parallel.context_before or "") + " "
        if not supported_context(lead + excerpt, (len(lead), len(lead) + len(excerpt))):
            return result
        if modal:
            if parallel.status_code != "CONFIRMADA_EXATA" or excerpt.casefold() != phrase:
                return result
            return parallel.model_copy(update={
                "status_code": "TEXTO_DIVERGENTE", "label": "Texto divergente", "confidence": "Baixa",
                "reference": ref.model_copy(update={"wording_match": "variant"}),
                "explanation": "A fonte diz “não se pode”. A consulta retira essa negação e mantém "
                               "apenas a segunda. Isso muda o sentido da passagem.",
                "variant_analysis": "A afirmação consultada difere da construção impessoal negativa da fonte.",
                "matched_translation": None, "translation_fidelity": None, "translation_language": None,
                "translator": None, "translation_edition": None,
            })
        if not (exact_span(phrase, excerpt) or _maxim_span(phrase, payload.attributed_to, excerpt)):
            return result
        tail = payload.quote[words[length].start():].strip(" .!?")
        if not tail or len(tail) > 140 or len(excerpt) > 160:
            return result
        location = parallel.work or "a obra consultada"
        if ref.pdf_page:
            location += f", p. {ref.pdf_page} do PDF"
        origin = "um texto secundário" if not ref.is_primary_source else "uma passagem"
        return self._with_related_passage(
            result, parallel, "partial",
            f"Apenas o início tem paralelo em {origin} ({location}). A redação encontrada é "
            f"“{excerpt}”. A continuação “{tail}” não foi confirmada. "
            "Essa ocorrência não sustenta a frase inteira nem sua atribuição.",
        )

    def _review_author(self, payload, language, result):
        requested = payload.attributed_to
        secondary = result.status_code in {"CITADA_EM_TEXTO_SECUNDARIO", "CITADA_POR_OUTRO_AUTOR"}
        if not secondary and (result.status_code != "AUTORIA_NAO_CONFIRMADA" or not result.author):
            return result
        if _is_work(requested) or _collective(requested):
            return result
        with SessionLocal() as db:
            ids = _author_scope(db, requested)
        if not ids:
            if secondary:
                return result
            return result.model_copy(update={
                "status_code": "ATRIBUICAO_NAO_VERIFICAVEL", "label": "Atribuição não verificável",
                "explanation": "O trecho aparece em obra de outro autor. Não identifiquei texto primário "
                               "pesquisável do autor solicitado no catálogo. A autoria permanece em aberto.",
            })
        hits, covered = self.text_search.search_in_chunks(payload.quote, ids)
        if hits:
            scoped = self._evaluate(payload, language, {h.chunk_id: h.score for h in hits}, {})
            if scoped.status_code in {"CONFIRMADA_EXATA", "TRADUCAO_FIEL", "PARAFRASE_PLAUSIVEL"}:
                return scoped
        if secondary:
            return result
        if not covered:
            return result.model_copy(update={
                "explanation": "O trecho foi localizado em outra obra. A cobertura do índice para o autor "
                               "solicitado é incompleta, o que impede avaliar a atribuição.",
            })
        return result.model_copy(update={
            "status_code": "ATRIBUICAO_DUVIDOSA", "label": "Atribuição duvidosa",
            "explanation": "O trecho foi localizado em obra de outro autor. A busca nas passagens indexadas "
                           "do autor solicitado não confirmou a atribuição. Isso não prova que seja falsa.",
        })

    @staticmethod
    def _candidate_chunks(db, requested, language, textual, semantic):
        """Examine distinct pages before revisiting complementary fragments."""
        # Preserve the leading results of both searches if semantic is always on.
        ids = list(dict.fromkeys([*list(textual)[:5], *semantic, *textual]))
        if len(ids) <= 1:
            if ids and (chunk := db.get(Chunk, ids[0])):
                yield chunk
            return

        # The catalogue also covers legacy hits without an indexed page key.
        pairs = db.query(Chunk, Book).join(
            Book, Book.id == Chunk.book_id,
        ).filter(Chunk.id.in_(ids))
        rows = {chunk.id: (chunk, book) for chunk, book in pairs}
        pages = {}
        fragments = []
        scans = set()
        for cid in ids:
            if cid not in rows:
                continue
            chunk, _ = rows[cid]
            key = (chunk.book_id, chunk.book_file_id, chunk.pdf_page) if chunk.pdf_page else (cid,)
            if _requires_transcription(chunk):
                # The page transcription is independent of each raw OCR fragment.
                scope = (key, chunk.chunk_author, chunk.chapter_or_section)
                if scope in scans:
                    continue
                scans.add(scope)
            if key in pages:
                fragments.append(cid)
            else:
                pages[key] = cid

        def priority(cid):
            chunk, book = rows[cid]
            section = _normalize_for_search(chunk.chapter_or_section or "")
            primary = book.is_primary_source and not _EDITORIAL_HEADING.match(section)
            if not primary or section.startswith(("apendice", "appendix")):
                return (False, False, False)
            return (True, _author_matches(requested, book, chunk),
                    language in _normalize_lang(book.language).split("+"))

        # Use metadata only for nomination. Leave room for the highest lexical
        # matches, including indirect quotations and unattributed anthologies.
        preferred = sorted(pages.values(), key=priority, reverse=True)[:2]
        for cid in dict.fromkeys([*preferred, *pages.values(), *fragments]):
            yield rows[cid][0]

    def verify(self, payload: VerifyCitationRequest) -> VerifyCitationResponse:
        language = _detect_language(payload.quote, hint=payload.language)
        predicate = predicate_wording(payload.quote) if not payload.language or language == "pt" else None
        if predicate:
            language = "pt"
        seen = set()
        pending = None

        def resolved(response):
            nonlocal pending
            if response.status_code == "REVISAO_NECESSARIA":
                pending = pending or response
                return False
            return response.status_code != "NAO_ENCONTRADA"

        def lexical(phrase, *, phrase_only=False):
            return {hit.chunk_id: hit.score for hit in self.text_search.search(
                phrase, attributed_to=payload.attributed_to, limit=15,
                query_language=language, raise_on_error=True, phrase_only=phrase_only,
            ) if hit.chunk_id not in seen}

        def semantic():
            try:
                return {hit.chunk_id: hit.score for hit in self.semantic_search.search(
                    payload.quote, limit=5, timeout=_SEMANTIC_FALLBACK_TIMEOUT,
                ) if hit.chunk_id not in seen}
            except (RuntimeError, OSError) as exc:
                _log.warning("Semantic verification unavailable: %s", type(exc).__name__)
                raise AcervoSearchUnavailable("Semantic verification unavailable") from exc

        try:
            textual = lexical(predicate or payload.quote)
            ran_semantic = _ALWAYS_RUN_SEMANTIC or not textual
            related = semantic() if ran_semantic else {}
            result = self._evaluate(payload, language, textual, related, seen=seen)
            if resolved(result):
                return self._review_author(payload, language, result)

            # Even a full page of lexical hits may contain no usable evidence.
            # Each pass releases the DB connection before the next search.
            hints = _maxim_variants(payload.quote, payload.attributed_to) or search_variants(payload.quote)
            original = _normalize_for_search(payload.quote, keep_numbers=True)
            alternatives = [h for h in dict.fromkeys(hints)
                            if _normalize_for_search(h, keep_numbers=True) != original]
            for hint in alternatives[:2]:
                # A bag-of-words retry on an inversion would repeat the same search.
                extra = lexical(hint, phrase_only=hint == inverted_wording(payload.quote))
                if extra:
                    result = self._evaluate(payload, language, extra, {}, seen=seen)
                    if resolved(result):
                        return self._review_author(payload, language, result)
            # A short quotation embedded in a long page can rank below many
            # unrelated word matches. Proximity nominates candidates only.
            if 2 <= len(original.split()) <= 64:
                extra = lexical(predicate or payload.quote, phrase_only=True)
                if extra:
                    result = self._evaluate(payload, language, extra, {}, seen=seen)
                    if resolved(result):
                        return self._review_author(payload, language, result)
            if not ran_semantic:
                extra = semantic()
                if extra:
                    result = self._evaluate(payload, language, {}, extra, seen=seen)
                    if resolved(result):
                        return self._review_author(payload, language, result)
            return pending or self._diagnose_missing(payload, language, result, seen=seen)
        except AcervoSearchUnavailable:
            return VerifyCitationResponse(
                status_code="BUSCA_INDISPONIVEL", label="Busca indisponível", confidence="Nenhuma",
                explanation="A busca do acervo está indisponível. Tente novamente em alguns instantes.",
            )

    def _evaluate(self, payload, language, textual, semantic, *, seen=None, parallel_only=False) -> VerifyCitationResponse:
        with SessionLocal() as db:
            candidates = []
            chunks = self._candidate_chunks(db, payload.attributed_to, language, textual, semantic)
            for index, chunk in enumerate(chunks):
                if index >= 10 or (index >= 5 and any(
                    hit.exact and hit.primary and hit.author_match and hit.text_basis != "unverified_index"
                    for hit in candidates
                )):
                    break
                chunk_id = chunk.id
                if seen is not None:
                    seen.add(chunk_id)
                hit = self._candidate(
                    db, payload, language, chunk, textual.get(chunk_id, 0.0), semantic.get(chunk_id, 0.0),
                    parallel_only=parallel_only,
                )
                if hit and hit.rank()[0]:
                    candidates.append(hit)
            if not candidates:
                return _not_found()
            best = max(candidates, key=_Evidence.rank)
            if (best.source_file and not best.confirmed_page and
                    (_ENABLE_PDF_PAGE_SCAN or not best.page) and (best.exact or best.known or best.conflict)):
                cid = best.chunk.id
                expanded = self._candidate(
                    db, payload, language, best.chunk, textual.get(cid, 0.0), semantic.get(cid, 0.0), scan=True,
                    parallel_only=parallel_only,
                )
                if expanded:
                    candidates[candidates.index(best)] = expanded
                    best = max(candidates, key=_Evidence.rank)
            return self._response(payload, best)

    def _response(self, payload, hit: _Evidence) -> VerifyCitationResponse:
        intrusion = _intrusion_score(payload.quote)
        result = self.classifier.classify(
            hit.score, hit.exact, hit.author_match, translation_fidelity=hit.fidelity,
            lexical_anchor=hit.anchor, intrusion_score=intrusion,
            ocr_similarity=hit.similarity, known_paraphrase_score=float(bool(hit.known)),
        )
        if hit.text_basis == "unverified_index" and result.code in {
            "CONFIRMADA_EXATA", "TRADUCAO_FIEL", "PARAFRASE_PLAUSIVEL",
        } and not hit.conflict and hit.primary and hit.author_match:
            return VerifyCitationResponse(
                status_code="REVISAO_NECESSARIA", label="Revisão necessária", confidence="Baixa",
                work=hit.book.title, reference=MatchReference(
                    collection=hit.book.collection or "", pdf_file_id=hit.chunk.book_file_id,
                    pdf_page=hit.page, edition_label=hit.book.edition_label,
                    language=hit.book.language, is_primary_source=hit.primary, text_basis=hit.text_basis,
                ),
                explanation="Só o índice indica essa passagem. Confira a redação, o contexto e a autoria "
                            "na edição antes de citar. Não foi possível validar o trecho na fonte.",
            )
        if hit.conflict:
            result = ClassificationResult("TEXTO_DIVERGENTE", "Texto divergente", "Baixa")
            variant = _difference_detail(payload.quote, hit.excerpt, hit.conflict)
            explanation = variant + " Confira a redação integral antes de citar."
            if not hit.primary or not hit.author_match:
                explanation += " A diferença textual não confirma a autoria solicitada."
        elif result.code == "NAO_ENCONTRADA":
            return _not_found()
        elif not hit.primary or not hit.author_match:
            if (hit.credit and hit.author and not _author_name_matches(hit.author, hit.credit)
                    and _author_name_matches(payload.attributed_to, hit.credit)):
                result = ClassificationResult("CITADA_POR_OUTRO_AUTOR", "Citada por outro autor", "Baixa")
                explanation = (f"{hit.author} atribui essas palavras a {hit.credit}. "
                               "A passagem documenta a citação indireta. A obra original não foi confirmada.")
            elif not hit.primary:
                result = ClassificationResult("CITADA_EM_TEXTO_SECUNDARIO", "Citada em texto secundário", "Baixa")
                opinion = _reported_opinion(hit.text, hit.span[0])
                if _hypothetical_belief(hit.text, hit.span[0]):
                    explanation = ("A frase expressa a crença de uma pessoa em um exemplo hipotético. "
                                   "O trecho não permite atribuir essa posição ao narrador. ")
                elif opinion:
                    narrator = hit.author or "A obra consultada"
                    explanation = (f"{narrator} relata uma opinião de {opinion}. "
                                   "O relato não equivale a uma declaração do próprio narrador "
                                   "nem a uma citação literal do pensador mencionado. ")
                    if hit.known == "inversion":
                        explanation += "A ordem das palavras difere da consulta. "
                elif hit.credit:
                    explanation = f"{hit.author or 'A obra consultada'} atribui essas palavras a {hit.credit}. "
                else:
                    explanation = "O trecho aparece em material de apoio, nota ou relato de terceiro. "
                explanation += "Essa ocorrência não comprova a autoria solicitada."
            else:
                result = ClassificationResult("AUTORIA_NAO_CONFIRMADA", "Autoria não confirmada", "Baixa")
                explanation = "A referência disponível não permite confirmar a autoria solicitada."
            variant = ("A redação encontrada é uma variante. A fonte não confirma a autoria solicitada."
                       if hit.known else "A localização do texto e a identificação do autor são verificações distintas.")
        elif result.code == "TRADUCAO_FIEL":
            result = ClassificationResult(result.code, "Coincide com a tradução consultada", "Média")
            explanation = ("A frase aparece na tradução de referência. A comparação com essa versão "
                           "não verifica, por si só, a fidelidade ao texto no idioma original.")
            variant = "Confira o tradutor, a edição e a passagem correspondente no original."
        elif result.code == "TRADUCAO_IMPRECISA":
            explanation = "A frase difere da tradução consultada. Confira ambas as redações e o original."
            variant = "Essa divergência, por si só, não permite julgar a qualidade da tradução."
        elif hit.known == "inversion":
            explanation = "Encontrei uma variante com a ordem das palavras invertida."
            variant = "Para citar literalmente, siga a ordem das palavras da edição."
        elif hit.known == "call":
            explanation = "A passagem descreve a mesma escolha com outra redação."
            variant = "Confira os termos usados pela edição para designar quem escolhe e quem é escolhido."
        elif hit.known == "number":
            explanation = "A quantidade é a mesma. A edição e a consulta usam grafias diferentes para o número."
            variant = "Para uma citação literal, conserve a grafia do número usada na edição."
        elif result.code == "PARAFRASE_PLAUSIVEL":
            explanation = ("A passagem tem redação semelhante. A coincidência de palavras, por si só, "
                           "não comprova que a formulação preserve o sentido da fonte.")
            variant = "Compare o sujeito, as condições e as negações no contexto antes de parafrasear."
        else:
            explanation = self.explainer.explain(
                payload, result, hit.book.title, hit.author,
                intrusion_score=intrusion, ocr_similarity=hit.similarity,
            )
            variant = _variant_analysis(
                exact_match=hit.exact, ocr_similarity=hit.similarity, lexical_anchor=hit.anchor,
                translation_fidelity=hit.fidelity, status_code=result.code, known_paraphrase_score=float(bool(hit.known)),
            )

        chunk, book, file = hit.chunk, hit.book, hit.source_file
        wording = "variant"
        if hit.exact:
            query = normalize_literal(payload.quote).strip(' .!…“”«»"')
            wording = "literal" if query == normalize_literal(hit.excerpt) else "normalized"
            if wording == "normalized":
                if result.code == "CONFIRMADA_EXATA":
                    explanation = ("Localizei a passagem após normalizar a escrita. "
                                   "Para citar literalmente, preserve a grafia e a pontuação da edição.")
                    variant = "A redação digitada e a da fonte têm diferenças de escrita."
                else:
                    explanation += " Para citar literalmente, preserve a grafia da edição."
        elif hit.fidelity in {"fiel", "imprecisa"} and not hit.known:
            wording = "translation"
        start, end = hit.span
        before = " ".join(hit.text[:start].split())[-600:]
        after = " ".join(hit.text[end:].split())[:600]
        if (hit.exact and not hit.conflict and len(re.findall(r"\w+", hit.excerpt)) <= 5
                and before and not re.search(r"[.!?…]\s*$", before)):
            explanation += (" A correspondência abrange só o fragmento. Confira no contexto "
                            "o sujeito da frase e eventuais negações antes de citar.")
        moved = hit.page != chunk.pdf_page
        translation = hit.translation
        label = book.source_label
        if label and re.match(r"^(?:google drive|gdrive|s3://|r2://)", label, re.I):
            label = None
        return VerifyCitationResponse(
            status_code=result.code, label=result.label, confidence=result.confidence,
            author=hit.author if hit.primary else None, work=book.title,
            reference=MatchReference(
                collection=book.collection or "", volume=chunk.volume,
                text_basis=hit.text_basis, wording_match=wording,
                column_start=None if moved else chunk.column_start or None,
                column_end=None if moved else chunk.column_end or None,
                chapter_or_section=" › ".join(hit.toc) or (None if moved else chunk.chapter_or_section),
                pdf_page=hit.page,
                visual_anchor=None if moved or chunk.visual_anchor == "col0" else chunk.visual_anchor,
                edition_label=book.edition_label, source_label=label, language=book.language,
                editor=file.editor if file else None, translator=file.translator if file else None,
                is_primary_source=hit.primary, pdf_file_id=chunk.book_file_id,
            ),
            original_language=book.language, source_version=book.edition_label,
            matched_excerpt=hit.excerpt, context_before=before or None, context_after=after or None,
            explanation=explanation, matched_translation=translation.text if translation else None,
            translation_language=translation.language if translation else None, translation_fidelity=hit.fidelity,
            translator=translation.translator if translation else None,
            translation_edition=translation.edition_label if translation else None, variant_analysis=variant,
        )
