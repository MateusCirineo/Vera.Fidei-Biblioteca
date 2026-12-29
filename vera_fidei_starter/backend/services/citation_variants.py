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
    # Substitute the quantity alone. Keep accents (especially é/e) intact.
    tokens = list(re.finditer(r"\w+", query))
    if len(tokens) != len(words):
        return []
    token = tokens[i]
    return [query[:token.start()] + other + query[token.end():] for other in quantity_forms(words[i])]


def supported_context(text: str, span: tuple[int, int]) -> bool:
    """A variant must remain an assertion in a single sentence."""
    start, end = span
    if re.search(r"[.?!;:]", text[start:end]) or re.match(r'[\s”"»]*\?', text[end:]):
        return False
    lead = normalize(re.split(r"[.!?;]", text[max(0, start-140):start])[-1])
    return not re.search(
        r"\b(?:(?:nao|nunca|jamais)(?: e| se pode| podemos| pode)?"
        r"(?: verdade| verdadeiro| justo| correto| possivel)?|(?:e )?(?:falso|incorreto|errado))"
        r"(?: dizer| afirmar| afirmar se| dizer se| admitir)?(?: que)?$", lead,
    )


def numeric_context(text: str, span: tuple[int, int]) -> bool:
    # If a quantity sits on the edge of a quotation we need an actual boundary
    # in the source too. Never take "dois" out of "cento e dois", or 12 of 12.000.
    start, end = span
    words = normalize(text[start:end], keep_numbers=True).split()
    if not words or not supported_context(text, span):
        return False
    if quantity(words[0]) is not None:
        lead = text[:start].rstrip()
        if lead and not re.search(r'(?:^|[^\d])[.!?;:,«“"]$', lead):
            return False
    if quantity(words[-1]) is not None:
        if not re.match(r'\s*(?:$|[.!?;:,»”"](?!\d))', text[end:]):
            return False
    return True


def numeric_span(query: str, text: str) -> tuple[int, int] | None:
    for variant in numeric_variants(query):
        if span := exact_span(variant, text, accept=numeric_context):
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


def assertion_context(text: str, span: tuple[int, int]) -> bool:
    left, right = span
    # Avoid dangling clauses, questions and words cut from another sentence.
    if not re.match(r"\s*(?:$|[.!;:,])", text[right:]):
        return False
    lead = text[max(0, left-60):left].rstrip()
    if lead and not re.search(r"[.!;,?]$|\b(?:portanto|logo|pois)$", lead, re.I):
        return False
    return supported_context(text, span)


def inversion_span(query: str, text: str) -> tuple[int, int] | None:
    variant = inverted_wording(query)
    return exact_span(variant, text, accept=assertion_context) if variant else None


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
        # The Twelve are a specific group. Other disciples cannot be assumed
        # to be apostles merely because the count happens to be the same.
        if value != "12":
            continue
        span = offsets[match.start()], offsets[match.end()-1] + 1
        if not supported_context(text, span):
            continue
        if value == requested:
            return span, False
        different = span, True
    return different
