from unittest.mock import Mock

import pytest

from search.text_search import AcervoSearchUnavailable, TextSearchClient


def test_extended_protocol_preserves_all_72_and_adds_distinct_controls():
    from scripts.check_citations import QUERIES
    from scripts.check_citations_61 import additions
    prior = QUERIES + additions(True)
    extended = QUERIES + additions(True, True)
    assert len(prior) == 72 and extended[:72] == prior
    assert len(extended) == len({case[0] for case in extended}) == 90
    assert len(set(extended)) == 90
    assert len({(author, quote) for _, author, quote, _ in extended}) == 90


def test_restricted_search_checks_index_coverage_and_ranks_the_phrase():
    client = object.__new__(TextSearchClient)
    client.es = Mock()
    data = {"total": {"value": 2, "relation": "eq"}, "hits": [
        {"_source": {"chunk_id": 82}, "_score": 0},
        {"_source": {"chunk_id": 83}, "_score": 7},
    ]}
    client.es.search.return_value = {"hits": data}
    hits, covered = client.search_in_chunks("Uma frase", [82, 83])
    assert covered and [x.chunk_id for x in hits] == [83]
    query = client.es.search.call_args.kwargs["body"]["query"]["bool"]
    assert query["filter"] == [{"terms": {"chunk_id": [82, 83]}}]
    assert query["minimum_should_match"] == 0
    assert not client.search_in_chunks("Uma frase", [82, 83, 84])[1]
    client.es.search.return_value = {"hits": data, "_shards": {"failed": 1}}
    with pytest.raises(AcervoSearchUnavailable):
        client.search_in_chunks("Uma frase", [82, 83])
