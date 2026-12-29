"""Evidence must support the words and polarity of the submitted quotation."""

import unicodedata

import pytest

from services.citation_integrity import (
    compare,
    exact_span,
    integrity_conflict,
    normalize,
    normalize_with_offsets,
)


@pytest.mark.parametrize(
    "query, source, expected, evidence",
    [
        ("Mortal é a alma", "Afirmou que imortal é a alma.", "word_boundary", "imortal"),
        ("a vida é breve", "Diz que a vida é brevemente vista.", "word_boundary", "brevemente"),
        ("Durante 13 anos", "Foi doente durante 12 anos.", "number", "12"),
        ("Chamou os discípulos", "Chamou os 12 discípulos.", "number", "12"),
        ("Serviu 2 anos e 3 dias", "Serviu 3 anos e 2 dias.", "number", "3 anos"),
        ("Deus muda", "Deus não muda.", "negation", "não muda"),
        ("Destrói a esperança", "O amor NÃO destrói a esperança.", "negation", "NÃO"),
        ("Tenhais Jesus na boca", "Não tenhais Jesus na boca!", "negation", "Não"),
        ("Vejais o mal", "Nunca vejais o mal.", "negation", "Nunca"),
        ("Pode dar testemunho", "Ninguém pode dar testemunho.", "negation", "Ninguém"),
        ("A fé não produz frutos", "A fé produz frutos.", "negation", "produz"),
        ("Gratia tollit naturam", "Gratia non tollit naturam.", "negation", "non"),
        ("The son loves", "The son never loves.", "negation", "never"),
        ("O homem ama Deus", "Deus ama o homem.", "order", "Deus ama"),
        ("O filho ama o pai com alegria", "O pai ama o filho com alegria.", "order", "pai ama"),
        ("Ele pode negar o amor de Deus", "Ele não o pode negar, o amor de Deus.", "negation", "não"),
        ("Viu a luz da vida", "O homem não viu a luz da vida.", "negation", "não viu"),
        ("O amor é a essência de toda a vida divina", "O amor não é a essência de toda a vida divina.", "negation", "não é"),
        ("A esperança não é um dom de Deus", "A esperança é um dom de Deus.", "negation", "é um dom"),
        ("A graça é de Deus", "A graça não é de Deus.", "negation", "não é de Deus"),
        ("Primeiro mandamento", "Não é o primeiro mandamento.", "negation", "Não é o primeiro"),
        ("É o alimento e a vida", "Não é o alimento e a vida.", "negation", "Não é o alimento"),
        ("1Cor 13, 4", "2Cor 13, 4", "number", "2Cor"),
        ("2 anos depois", "12 anos depois", "number", "12"),
        ("Foi 13Anos depois", "Foi 12Anos depois.", "number", "12Anos"),
        ("Igreja fundada e 148 constituída", "Igreja fundada e 147 constituída.", "number", "147"),
    ],
)
def test_changed_word_or_sense_blocks_confirmation(query, source, expected, evidence):
    result = compare(query, source)
    assert result.exact_span is None
    assert result.conflict == expected
    start, end = result.evidence_span
    assert evidence in source[start:end]


def test_omitting_one_of_two_negations_is_not_a_faithful_variant():
    source = (
        "Quem ama a Igreja? Outra pergunta sobre a Igreja e o Pai. "
        "Ele diz: Não pode ter Deus por Pai quem não tem a Igreja por Mãe."
    )
    query = "Pode já ter Deus por Pai quem não tem a Igreja por Mãe"
    assert integrity_conflict(query, source) == "negation"
    assert integrity_conflict("Não " + query, source) is None


@pytest.mark.parametrize(
    "query, source, excerpt",
    [
        ("O amor", "Imitou o amoroso. Mas O AMOR permanece.", "O AMOR"),
        ("A paz está aqui", "Não! A paz está aqui.", "A paz está aqui"),
        ("Pode amar", "Não pode amar. Ele pode amar.", "pode amar"),
        ("Mortal é o homem", "Imortal é o homem? Mortal é o homem!", "Mortal é o homem"),
        ("Ouvi as palavras", "1Ouvi as palavras. 2Guardai a promessa.", "Ouvi as palavras"),
        ("Guardai a promessa", "1Ouvi as palavras. 2Guardai a promessa.", "Guardai a promessa"),
        ("O príncipe deste mundo", "7. 1O príncipe deste mundo", "O príncipe deste mundo"),
        ("Cristo está entre os humildes", "16,1Cristo está entre os humildes", "Cristo está entre os humildes"),
        ("1Cor 13, 4", "Palavras de 1Cor 13, 4.", "1Cor 13, 4"),
        ("1Cor 13, 4", "2Cor 13, 4. E também 1Cor 13, 4.", "1Cor 13, 4"),
        ("1cor 13, 4", "1Cor 13, 4", "1Cor 13, 4"),
        ("1 Cor 13, 4", "1Cor 13:4", "1Cor 13:4"),
        ("1Cor 13, 4", "1 Cor 13, 4", "1 Cor 13, 4"),
        ("Fez 12 anos", "3Fez 12 anos.", "Fez 12 anos"),
        ("Alegrai-vos no Senhor", "4ALEGRAI-VOS NO SENHOR.", "ALEGRAI-VOS NO SENHOR"),
        ("A bênção do Senhor", "A bên-\nção do Senhor é boa.", "A bên-\nção do Senhor"),
        ("A fe nao perece", "“A fé não perece.”", "A fé não perece"),
        ("A esperança renasce", "A espe\u00adrança renasce.", "A espe\u00adrança renasce"),
        ("O amor é bom", "O amor e\u0301 bom.", "O amor e\u0301 bom"),
        ("Recebeu a fé", "Recebeu a fe\u0301.", "Recebeu a fe\u0301"),
        ("Tinha 12 anos", "O filho tinha 12 anos.", "tinha 12 anos"),
        ("A igreja fundada e constituída", "A igreja fundada e 147 constituída.", "A igreja fundada e 147 constituída"),
    ],
)
def test_exact_quote_uses_safe_occurrence_and_original_offsets(query, source, excerpt):
    span = exact_span(query, source)
    assert span is not None
    assert source[slice(*span)] == excerpt
    assert integrity_conflict(query, source) is None


@pytest.mark.parametrize("text", [
    "Há 12 apóstolos. Há 13 discípulos. 1Celebram a alegria.",
    "A fé.3 — À Igreja\n147\nPedro e Paulo; tradição. ΟΣ",
    unicodedata.normalize("NFD", "A bênção de Deus é poderosa!"),
    "Um bem-aventurado, aos 125 anos, tem fé.",
    "Bên-\nção e tradi- ção.",
])
def test_normalization_agrees_with_its_offset_map(text):
    value, offsets = normalize_with_offsets(text)
    assert value == normalize(text)
    assert len(offsets) == len(value)
    assert offsets == sorted(offsets)


def test_an_unrelated_sentence_does_not_change_polarity_or_quantity():
    source = "Não voltará em 12 dias. O servo regressa à casa do pai no domingo."
    assert integrity_conflict("O servo regressa à casa do pai domingo", source) is None
    assert integrity_conflict("Deus não abandona", "Deus perdoa aos filhos.") is None


def test_quantities_do_not_disappear_with_punctuation_or_line_breaks():
    assert normalize("Ele curou 123 pessoas e 147 homens.") == "ele curou 123 pessoas e 147 homens"
    assert not exact_span("A espera durou 13 anos", "A espera durou\n12\nanos.")
    assert not exact_span("O homem cultiva árvores", "O homem cultiva 36 árvores.")
    assert not exact_span("...", "Não te detenhas.")


def test_omitted_negation_is_included_in_the_reported_evidence():
    source = "Deus é imortal. O homem não é mortal por acaso."
    result = compare("É mortal por acaso", source)
    assert result.conflict == "negation"
    assert source[slice(*result.evidence_span)] == "não é mortal por acaso"


def test_initial_negation_changes_only_the_first_occurrence_of_a_repeated_verb():
    statement = "Sou trigo de Deus e sou moído pelos dentes das feras"
    query = "Não " + statement.lower()
    sentence = statement + ", para encontrar-me como pão puro de Cristo"
    source = "Deixai-me ser comida para as feras. " + sentence + "."
    result = compare(query, source)
    assert result.conflict == "negation"
    assert source[slice(*result.evidence_span)] == sentence


def test_repeated_verb_preserves_independent_literal_support_and_existing_denials():
    statement = "Sou servo da verdade e sou amigo da paz"
    denial = "Não " + statement.lower()
    for query, other in [(statement, denial), (denial, statement)]:
        source = f"{other}. {query}."
        result = compare(query, source)
        assert result.conflict is None
        assert source[slice(*result.exact_span)] == query
    assert integrity_conflict(denial, "Nunca " + statement.lower()) is None


def test_different_verb_is_not_a_polarity_conflict_by_itself():
    assert integrity_conflict(
        "A graça não destrói a natureza, mas a aperfeiçoa",
        "A graça aperfeiçoa a natureza.",
    ) is None


@pytest.mark.parametrize("query,source,reason", [
    ("Falou com cinco discípulos", "Falou com sete discípulos.", "number"),
    ("Viviam ali doze discípulos", "Viviam ali 13 discípulos.", "number"),
    ("Não busqueis sempre os bens desta vida passageira", "Buscai sempre os bens desta vida passageira.", "negation"),
    ("Servi aos pobres e não aos ricos", "Servi aos ricos e não aos pobres.", "contrast"),
    ("O irmão guardou a palavra recebida com grande tristeza", "O irmão guardou a palavra recebida com grande alegria.", "wording"),
])
def test_localized_changes_in_a_parallel_passage(query, source, reason):
    assert integrity_conflict(query, source) == reason


@pytest.mark.parametrize("query,source", [
    ("Falou com doze discípulos", "Falou com 12 discípulos."),
    ("Não busqueis sempre os bens desta vida passageira dos ricos", "Buscai sempre os bens desta vida passageira."),
    ("Os servidores vivem nesta casa", "Os servidores vivem naquela cidade."),
    ("Não pode já ter Deus por Pai quem não tem a Igreja por Mãe", "Não pode ter Deus por Pai quem não tem a Igreja por Mãe."),
    ("Fazei o bem aos homens e a todos os pobres", "Fazei o bem aos homens."),
    ("O povo recebeu a palavra de Deus com verdadeira alegria", "O povo recebeu a palavra de Deus com verdadeira alegria e gratidão."),
    ("O irmão recebeu o pão da mesa", "O irmão recebeu o pão na mesa."),
])
def test_no_conflict_without_a_supported_difference(query, source):
    assert integrity_conflict(query, source) is None
