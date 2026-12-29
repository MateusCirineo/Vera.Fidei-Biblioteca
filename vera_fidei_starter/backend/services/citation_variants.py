"""Conservative alternatives for matching a complete quotation, never isolated keywords."""

from services.citation_integrity import exact_span, normalize, quantity, quantity_forms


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
