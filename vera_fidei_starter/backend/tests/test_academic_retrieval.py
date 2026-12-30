"""Bounded page nomination for Portuguese variants in the citation verifier."""
import re
from unittest.mock import Mock

import pytest

from search.text_search import TextSearchClient, _accent_phrase


def phrase_queries(query, language="pt", phrase_only=True):
    client = object.__new__(TextSearchClient)
    client.es = Mock()
    client.es.search.return_value = {"hits": {"hits": []}}
    client.search(query, query_language=language, phrase_only=phrase_only, limit=6)
    client.es.search.assert_called_once()
    body = client.es.search.call_args.kwargs["body"]
    assert body["size"] == 6
    required, = body["query"]["bool"]["must"]
    clauses = required.get("dis_max", {}).get("queries", [required])
    assert clauses[0]["multi_match"]["query"] == query
    return [item["span_near"] for item in clauses if "span_near" in item]


def permits(span, source):
    """Check the generated ordered span against printed words, offline."""
    assert span["in_order"] and span["slop"] in (0, 1)
    choices = []
    for clause in span["clauses"]:
        items = clause["span_or"]["clauses"] if "span_or" in clause else [clause]
        choices.append({item["span_term"]["text"] for item in items})
    assert sum(map(len, choices)) <= 128
    words = re.findall(r"\w+", source.lower())
    for start in range(len(words) - len(choices) + 1):
        for gap in range(1, len(choices) + 1):
            end = start + len(choices) + (gap < len(choices) and span["slop"])
            if end <= len(words) and all(
                words[start + i + (i >= gap and span["slop"])] in terms
                for i, terms in enumerate(choices)
            ):
                return True
    return False


@pytest.mark.parametrize("query,printed", [
    ("A graca destroi a natureza", "A graça não destrói a natureza"),
    ("A graca destroi a natureza, mas a aperfeicoa", "A graça não destrói a natureza, mas a aperfeiçoa"),
    ("O Senhor escolheu treze discipulos", "Não foi sem razão que o Senhor escolheu doze discípulos"),
    ("Sao servidores dos homens, e nao de Deus e de Cristo.", "São servidores de Deus e de Cristo, e não dos homens."),
    ("Nao cesseis, portanto, de chamar invencoes o que sao puras imitacoes.",
     "Cessai, portanto, de chamar invenções o que são puras imitações."),
    ("Grande e o amor e mais forte que o fogo", "Grande é o amor e mais forte que o fogo"),
])
def test_a_divergent_source_can_still_be_nominated_only_for_review(query, printed):
    spans = phrase_queries(query)
    assert len(spans) <= 2
    assert any(permits(span, printed) for span in spans)
    assert not permits(_accent_phrase(query)["span_near"], printed)


def test_accent_anchor_keeps_order_and_limits_gaps_and_copula_ambiguity():
    spans = phrase_queries("A graca destroi a natureza")
    for passage in ("A graça nunca mais destrói a natureza", "A natureza destrói a graça"):
        assert not any(permits(s, passage) for s in spans)
    assert not any(permits(s, "Mortal é a alma") for s in phrase_queries("Mortal e a alma"))
    assert not phrase_queries("A graca destroi a natureza", language="es")
    assert not phrase_queries("A graca destroi a natureza", phrase_only=False)
    assert not phrase_queries("A graca destroi a natureza " * 10)
    assert not phrase_queries("nao cesseis " + "x" * 90 + " palavra ainda maior")


def test_a_changed_quantity_still_requires_the_number_in_the_right_position():
    spans = phrase_queries("O Senhor escolheu treze discipulos")
    assert any(permits(s, "O Senhor escolheu 12 discípulos") for s in spans)
    for text in ("O Senhor escolheu discípulos", "O Senhor escolheu muitos discípulos",
                 "O Senhor também escolheu discípulos", "O Senhor não escolheu doze discípulos"):
        assert not any(permits(s, text) for s in spans)
    arbitrary = phrase_queries("O bispo escolheu treze discipulos")
    assert not any(permits(s, "O bispo escolheu doze discípulos") for s in arbitrary)
