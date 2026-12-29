"""Conservative alternatives for matching a complete quotation, never isolated keywords."""

import re

from services.citation_integrity import exact_span, normalize, normalize_with_offsets, quantity, quantity_forms


def numeric_variants(query: str) -> list[str]:
    words = normalize(query, keep_numbers=True).split()
    numbers = [i for i, word in enumerate(words) if quantity(word) is not None]
    # No expansions of compound numbers, bare verse references or single numerals.
    if len(numbers) != 1 or sum(len(w) >= 4 and not quantity(w) for w in words) < 2:
        return []
    i = numbers[0]
    return [" ".join([*words[:i], other, *words[i+1:]]) for other in quantity_forms(words[i])]


def numeric_span(query: str, text: str) -> tuple[int, int] | None:
    for variant in numeric_variants(query):
        if span := exact_span(variant, text):
            return span
    return None


# Only invert an explicit predicate adjective and an article-led subject.
# Swapping two nouns or a verb's arguments can reverse the proposition.
_ADJECTIVES = frozenset("imortal mortal fiel infiel eterno eterna justo justa santo santa".split())


def inverted_wording(query: str) -> str | None:
    words = query.casefold().strip(" .!").split()
    if len(words) != 4 or not all(word.isalpha() for word in words):
        return None
    a, b, c, d = words
    if a in _ADJECTIVES and b == "é" and c in {"a", "o"}:
        return f"{c} {d} é {a}"
    if a in {"a", "o"} and c == "é" and d in _ADJECTIVES:
        return f"{d} é {a} {b}"
    return None


def inversion_span(query: str, text: str) -> tuple[int, int] | None:
    variant = inverted_wording(query)
    if not variant or not (span := exact_span(variant, text)):
        return None
    left, right = span
    # Avoid dangling clauses, questions and words cut from another sentence.
    if (re.search(r"[.?!;:]", text[left:right]) or
            not re.match(r"\s*(?:$|[.!;:,])", text[right:])):
        return None
    lead = text[max(0, left-60):left].rstrip()
    if lead and not re.search(r"[.!;:,?]$|\b(?:portanto|logo|pois)$", lead, re.I):
        return None
    return span


# Keep the two titles and the two roles local to this Gospel event. They
# are not interchangeable in arbitrary texts or in the author catalogue.
_CALL = re.compile(r"\b(?:jesus cristo|cristo|jesus|o senhor) escolheu (\w+) (?:apostolos|discipulos)\b")


def call_quantity(query: str) -> str | None:
    match = _CALL.fullmatch(normalize(query, keep_numbers=True))
    return quantity(match[1]) if match else None


def search_variants(query: str) -> list[str]:
    """Hints only. The service always evaluates the user's original quotation."""
    variants = numeric_variants(query)
    if value := call_quantity(query):
        written = next(iter(quantity_forms(value)), value)
        variants.insert(0, f"o senhor escolheu {written} discípulos")
    if inverted := inverted_wording(query):
        variants.append(inverted)
    return variants


def call_span(query: str, text: str) -> tuple[tuple[int, int], bool] | None:
    requested = call_quantity(query)
    if not requested:
        return None
    source, offsets = normalize_with_offsets(text, keep_numbers=True)
    different = None
    for match in _CALL.finditer(source):
        value = quantity(match[1])
        if not value:
            continue
        span = offsets[match.start()], offsets[match.end()-1] + 1
        if re.search(r"[.?!;:]", text[slice(*span)]) or text[span[1]:].lstrip().startswith("?"):
            continue
        if value == requested:
            return span, False
        different = span, True
    return different
