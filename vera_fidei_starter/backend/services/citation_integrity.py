"""Compare a quotation with the actual words surrounding each occurrence."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache


Span = tuple[int, int]
SpanFilter = Callable[[str, Span], bool]


@dataclass(frozen=True)
class Comparison:
    """Half-open offsets into the unmodified source, never into normalized text."""

    exact_span: Span | None = None
    conflict: str | None = None
    evidence_span: Span | None = None


# Possible verse markers and folios interrupting coordinated participles are
# layout hints in a PDF. Never discard such a number typed into the quotation.
_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u00ad\u2010\u2011]\s*(?=[^\W\d_])")
_NUMBER_HINT = re.compile(
    r"\b\d{1,3}(?=[A-ZÁÀÂÃÉÊÍÓÔÕÚÇ])"
    r"|(?P<prefix>\b\w+(?:ad|[ií]d)[oa]\s+e\s+)\d{2,4}(?=\s+\w+(?:ad|[ií]d)[oa]\b)"
)
_LAYOUT = re.compile(_HYPHEN.pattern + "|" + _NUMBER_HINT.pattern)
_NUMBER_WORD = re.compile(r"(?<=\d)(?=[^\W\d_])")
_SEPARATORS = re.compile(r"\W+")
_SENTENCE = re.compile(r"[^.!?;:…]+")
_PORTUGUESE_E = re.compile(r"\b[eé]\b")
_ADJECTIVES = frozenset("imortal mortal fiel infiel eterno eterna justo justa santo santa".split())
_DENIED_REPORT = re.compile(
    r"\b(?:(?:nao|nunca|jamais) (?:se )?(?:posso|podes|pode|podemos|podeis|podem) "
    r"(?:dizer|afirmar|admitir)|nao e (?:verdade|verdadeiro|correto)"
    r"|e (?:falso|incorreto|errado)(?: dizer| afirmar| admitir)?) que $"
)
_NEGATION = frozenset(
    "nao nunca nem jamais ninguem nada nenhum nenhuma non ne nemo nullus nihil "
    "not never neither nobody nothing nadie aucun aucunement".split()
)
_CLITICS = frozenset("a o as os me te se nos vos lhe lhes".split())
_AFTER_COPULA = frozenset("a o as os um uma de da do dos das em no na nos nas".split())
_FUNCTION_WORDS = frozenset(
    "a o as os e um uma de do da dos das que ao aos por para em no na com "
    "the an of in to and et".split()
)
# "Um" and "uma" also serve as articles. Do not treat them as quantities.
_CARDINALS = dict(zip(
    "zero dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze "
    "dezesseis dezessete dezoito dezenove vinte trinta quarenta cinquenta sessenta "
    "setenta oitenta noventa cem mil".split(),
    [0, *range(2, 21), *range(30, 101, 10), 1000],
))
_CARDINALS.update(duas=2, catorze=14, dezasseis=16, dezassete=17, dezanove=19)


def quantity(token: str) -> str | None:
    if token.isdecimal():
        return token
    return str(_CARDINALS[token]) if token in _CARDINALS else None


def quantity_forms(token: str) -> tuple[str, ...]:
    value = quantity(token)
    if value is None:
        return ()
    words = tuple(word for word, number in _CARDINALS.items() if str(number) == value)
    return words if token.isdecimal() else (value,)


@lru_cache(maxsize=2048)
def _fold(char: str) -> str:
    if char.isascii():
        return char
    return "".join(c for c in unicodedata.normalize("NFD", char) if unicodedata.category(c) != "Mn")


def normalize(text: str, *, keep_numbers: bool = False) -> str:
    """Normalize case, accents, whitespace and layout without losing quantities."""
    text = _HYPHEN.sub("", text) if keep_numbers else _LAYOUT.sub(r"\g<prefix>", text)
    if not text.isascii():
        text = "".join(map(_fold, text))
    text = _SEPARATORS.sub(" ", text).strip().lower()
    return _NUMBER_WORD.sub(" ", text) if keep_numbers else text


def normalize_with_offsets(text: str, *, keep_numbers: bool = False) -> tuple[str, list[int]]:
    """As normalize(), retaining the source index of every surviving character."""
    ignored = {
        i
        for m in (_HYPHEN if keep_numbers else _LAYOUT).finditer(text)
        for i in range(m.end("prefix") if m.lastgroup == "prefix" else m.start(), m.end())
    }
    chars, offsets = [], []
    for index, original in enumerate(text):
        if index in ignored:
            continue
        for char in _fold(original):
            if keep_numbers and char.isalpha() and chars and chars[-1].isdecimal():
                # Represent "1Cor" as "1 Cor" without dropping the book number.
                chars.append(" ")
                offsets.append(index)
            if not (char.isalnum() or char == "_"):
                if not chars or chars[-1] == " ":
                    continue
                char = " "
            chars.append(char)
            offsets.append(index)
    if chars and chars[-1] == " ":
        chars.pop()
        offsets.pop()
    # Lowercase as a whole to preserve contextual forms such as Greek final sigma.
    return "".join(chars).lower(), offsets


def _source_span(text: str, offsets: list[int], start: int, end: int) -> Span:
    stop = offsets[end - 1] + 1
    while stop < len(text) and unicodedata.category(text[stop]) == "Mn":
        stop += 1
    return offsets[start], stop


def _negator(words: list[str], index: int) -> int | None:
    """Attach a negation to its predicate, including 'não o diz' and 'não é um dom'."""
    j = index - 1
    if j > 0 and words[j] in _AFTER_COPULA and words[j - 1] == "e":
        j -= 1
    if j >= 0 and (words[j] == "e" or words[j] in _CLITICS):
        j -= 1
    return j if j >= 0 and words[j] in _NEGATION else None


def _preceding_negation(source: str, normalized: str, offsets: list[int], start: int) -> int | None:
    left = max(0, start - 48)
    # Keep the denial when the match starts at the claim after "que".
    if report := _DENIED_REPORT.search(normalized, left, start):
        pos = report.start()
        if normalized.startswith("e ", pos) and normalized[:pos].endswith("nao "):
            return None
    else:
        previous = normalized[left:start].split()
        index = _negator(previous, len(previous))
        if index is None:
            return None
        pos = start - len(" ".join(previous[index:])) - 1
    if pos and normalized[pos - 1] != " ":
        return None
    # "Não! A paz..." is not "não a paz...".
    if not re.search(r"[.!?,;:…]", source[offsets[pos]:offsets[start]]):
        return pos
    return None


def predicate_wording(query: str) -> str | None:
    """Suggest a copula only for an adjective and an article-led subject."""
    words = unicodedata.normalize("NFC", query.casefold()).strip(' .!«»“”"').split()
    if len(words) != 4 or not all(word.isalpha() for word in words):
        return None
    a, b, c, d = words
    if a in _ADJECTIVES and b in {"e", "é"} and c in {"a", "o"}:
        return f"{a} é {c} {d}"
    if a in {"a", "o"} and c in {"e", "é"} and d in _ADJECTIVES:
        # "O justo e fiel" may simply coordinate two adjectives.
        if c == "e" and b in _ADJECTIVES:
            return None
        return f"{a} {b} é {d}"
    return None


def _literal(query: str, text: str, normalized: str, offsets: list[int], raw: str,
             accept: SpanFilter | None = None) -> Comparison | None:
    rejected = None
    start = normalized.find(query)
    if start < 0:
        return None
    # Punctuation around a question cannot turn a conjunction into a verb.
    # The stricter search/inversion rule still sees the original punctuation.
    expected = _PORTUGUESE_E.findall(predicate_wording(query) or unicodedata.normalize("NFC", raw.lower()))
    ambiguous = False
    while start >= 0:
        end = start + len(query)
        if "é" in expected:
            # Even an accentless predicate needs a printed verb. Check before
            # assigning a conflict so a conjunction cannot prove a negation.
            occurrence = text[slice(*_source_span(text, offsets, start, end))]
            if expected != _PORTUGUESE_E.findall(unicodedata.normalize("NFC", occurrence.lower())):
                ambiguous = True
                start = normalized.find(query, start + 1)
                continue
        if (start and normalized[start - 1] != " ") or (end < len(normalized) and normalized[end] != " "):
            if rejected is None:
                left = normalized.rfind(" ", 0, start) + 1
                right = normalized.find(" ", end)
                span = _source_span(text, offsets, left, right if right != -1 else len(normalized))
                cuts_number = (
                    (left < start and query[0].isdecimal() and normalized[start - 1].isdecimal())
                    or (end < len(normalized) and query[-1].isdecimal() and normalized[end].isdecimal())
                )
                rejected = Comparison(conflict="number" if cuts_number else "word_boundary", evidence_span=span)
        else:
            negator = _preceding_negation(text, normalized, offsets, start)
            if negator is None:
                span = _source_span(text, offsets, start, end)
                if accept is not None and not accept(text, span):
                    start = normalized.find(query, start + 1)
                    continue
                return Comparison(exact_span=span, evidence_span=span)
            span = _source_span(text, offsets, negator, end)
            rejected = Comparison(conflict="negation", evidence_span=span)
        # A rejected substring must not hide a later, independent valid occurrence.
        start = normalized.find(query, start + 1)
    # Do not pass the same rejected words to the accent-insensitive similarity check.
    return rejected or (Comparison() if ambiguous else None)


def _polarities(words: list[str], common: set[str]) -> dict[str, set[bool]]:
    result: dict[str, set[bool]] = {}
    for i, word in enumerate(words):
        if word in common:
            result.setdefault(word, set()).add(_negator(words, i) is not None)
    return result


def content_terms(words: list[str]) -> set[str]:
    """Distinct lexical anchors, excluding negators, quantities and function words."""
    return {w for w in words if quantity(w) is None} - _NEGATION - _FUNCTION_WORDS


def imperative_contrast(query: list[str], source: list[str]) -> bool:
    """Portuguese plural imperatives change endings after 'não'."""
    if not query or not source:
        return False
    tail = len(query) - (2 if query[0] == "nao" else 1)
    if source[0] == "nao":
        query, source = source, query
    if query[0] != "nao" or tail < 4 or len(query) < tail + 2 or len(source) < tail + 1:
        return False
    negative, positive = query[1], source[0]
    # Require the rest of the request verbatim. Do not stem arbitrary verbs.
    if query[2:2 + tail] != source[1:1 + tail] or len(content_terms(query[2:2 + tail])) < 3:
        return False
    for suffix, ending in (("ai", "eis"), ("ei", "ais"), ("i", "ais")):
        if positive.endswith(suffix) and negative.endswith(ending):
            stem = positive[:-len(suffix)]
            neg_stem = re.sub("qu$", "c", re.sub("gu$", "g", negative[:-len(ending)]))
            if len(stem) >= 3 and stem == neg_stem:
                return True
    return False


def _repeated_negation(query: list[str], source: list[str], common: set[str]) -> bool:
    # A set of polarities loses the position of a repeated verb. Align the
    # complete wording first, then check each occurrence in its own context.
    if _NEGATION.isdisjoint(query) and _NEGATION.isdisjoint(source):
        return False
    anchors = [word for word in query if word in common]
    if len(anchors) == len(common):
        return False
    q = [i for i, word in enumerate(query) if word not in _NEGATION]
    s = [i for i, word in enumerate(source) if word not in _NEGATION]
    for start in range(len(s) - len(q) + 1):
        if query[q[0]] != source[s[start]]:
            continue
        part = s[start:start + len(q)]
        if all(query[i] == source[j] for i, j in zip(q, part)):
            return any((_negator(query, i) is None) != (_negator(source, j) is None)
                       for i, j in zip(q, part) if query[i] in common)
    return False


def _parallel_change(query: list[str], source: list[str], common: set[str]) -> str | None:
    """Compare locally aligned wording, never just two bags of similar words."""
    size = len(query)
    if size > 128 or len(common) < 3:
        return None
    if imperative_contrast(query, source) or _repeated_negation(query, source, common):
        return "negation"
    for start in range(len(source) - size + 1):
        if source[start] != query[0]:
            continue
        part = source[start:start + size]
        if "nao" in query and "nao" in part:
            # "X e não Y" changed to "Y e não X", with the same lead.
            i, j = query.index("nao"), part.index("nao")
            left, right = query[i+1:], part[j+1:]
            pivot = i - 1 - len(right)
            if (pivot > 0 and left and right and left != right
                    and query[i-1] == "e" and part[j-1] == "e"
                    and query[:pivot] == part[:pivot]
                    and query[pivot:i-1] == right and part[pivot:j-1] == left):
                return "contrast"
        if size < 7 or len(common) < 5:
            continue
        # One replaced content word, optionally with its preposition.
        changes = [i for i, (a, b) in enumerate(zip(query, part)) if a != b]
        if len(changes) == 2:
            a, b = changes
            if b != a + 1 or not {query[a], part[a]} <= {"de", "do", "da", "dos", "das"}:
                continue
        elif len(changes) != 1:
            continue
        end = changes[-1]
        if (content_terms([query[end]]) and content_terms([part[end]])
                and len(content_terms(query) & content_terms(part)) >= 5):
            return "wording"
    return None


def _variant_conflict(query: list[str], sentence: list[str], common: set[str]) -> str | None:
    # Compare quantities in the candidate passage, not a count from another
    # sentence or an unrelated verse number preceding the first shared term.
    positions = [i for i, w in enumerate(sentence) if w in common]
    first, last = positions[0], positions[-1]
    if quantity(query[0]) is not None and first:
        first -= 1
    if quantity(query[-1]) is not None:
        last += 1
    q_numbers = [n for w in query if (n := quantity(w)) is not None]
    s_numbers = [n for w in sentence[first:last + 1] if (n := quantity(w)) is not None]
    if q_numbers != s_numbers:
        return "number"
    aligned = _parallel_change(query, sentence, common)
    if aligned:
        return aligned
    q_polarities = _polarities(query, common)
    s_polarities = _polarities(sentence, common)
    if any(q_polarities[w].isdisjoint(s_polarities[w]) for w in common):
        return "negation"
    # A reversed triple (actor, verb, object) remains suspect even when the
    # sentences share an unchanged introduction or a long identical ending.
    q_order = list(dict.fromkeys(w for w in query if w in common))
    ranks = {word: index for index, word in enumerate(q_order)}
    order = [ranks[w] for w in dict.fromkeys(sentence) if w in common]
    if order == [1, 0]:
        return "order"
    highest = middle = -1
    for rank in order:
        if rank < middle:
            return "order"
        if rank < highest:
            middle = max(middle, rank)
        highest = max(highest, rank)
    return None


def compare(query: str, source: str) -> Comparison:
    """Prefer a safe literal match. For variants compare the closest sentence.

    Absence of a conflict never establishes that a paraphrase is supported.
    The caller still has to evaluate similarity, provenance and authorship.
    """
    normalized_query = normalize(query, keep_numbers=True)
    if not normalized_query or not source:
        return Comparison()
    normalized, offsets = normalize_with_offsets(source, keep_numbers=any(map(str.isdecimal, query)))
    literal = _literal(normalized_query, source, normalized, offsets, query)
    if literal:
        return literal

    words = normalized_query.split()
    terms = content_terms(words)
    best_score = (0, 0)
    best = Comparison()
    # A submitted colon can connect a claim to its enumeration. Keep those
    # together when comparing amounts, without crossing a sentence boundary.
    sentences = re.compile(r"[^.!?;…]+") if ":" in query else _SENTENCE
    for match in sentences.finditer(source):
        start = bisect_left(offsets, match.start())
        end = bisect_left(offsets, match.end())
        sentence = normalized[start:end].split()
        common = terms & content_terms(sentence)
        if not common or len(common) * 2 < len(terms):
            continue
        score = len(common), -abs(len(words) - len(sentence))
        if score > best_score:
            best_score = score
            conflict = _variant_conflict(words, sentence, common)
            left = match.end() - len(match[0].lstrip())
            right = match.start() + len(match[0].rstrip())
            best = Comparison(conflict=conflict, evidence_span=(left, right))
    return best


def numbered_note_lead(normalized_lead: str) -> bool:
    """A note embedded in a chapter needs an editorial cue as well as a number."""
    return bool(re.search(r"\b\d{1,4} (?:cf |cfr |apud |expressao semelhante\b).{0,135}$", normalized_lead))


def exact_span(query: str, source: str, *, accept: SpanFilter | None = None) -> Span | None:
    normalized_query = normalize(query, keep_numbers=True)
    if not normalized_query or not source:
        return None
    normalized, offsets = normalize_with_offsets(source, keep_numbers=any(map(str.isdecimal, query)))
    result = _literal(normalized_query, source, normalized, offsets, query, accept)
    return result.exact_span if result else None


def integrity_conflict(query: str, source: str) -> str | None:
    return compare(query, source).conflict
