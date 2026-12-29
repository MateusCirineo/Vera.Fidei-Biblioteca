"""Replay the citation review against an existing read-only PostgreSQL connection.

Run from the backend with PGOPTIONS='-c default_transaction_read_only=on'
and python -B -m scripts.check_citations. Print one JSON result per input.
No migrations, seeding, index creation, API calls or account history writes.
"""
import json

from sqlalchemy import text

from models.database import SessionLocal
from schemas.citation import VerifyCitationRequest
from search.text_search import Elasticsearch, TextSearchClient, settings
from search.semantic_search import SemanticSearchClient
from services.verification_service import (
    CombinedScorer, DeterministicClassifier, ResultExplainer, VerificationService,
)

QUERIES = (
    ("R1", "Santo Irineu de Lião", "Doente durante 12 anos, foi curada pela vinda do Senhor, quando tocou a orla da veste", None),
    ("R2", "Santo Irineu de Lião", "Doente durante 13 anos, foi curada pela vinda do Senhor, quando tocou a orla da veste", None),
    ("S1", "Santo Irineu de Lião", "Imortal e poderoso ao ponto de conceder a imortalidade ao mortal e a eternidade ao temporário", None),
    ("S2", "Santo Irineu de Lião", "Mortal e poderoso ao ponto de conceder a imortalidade ao mortal e a eternidade ao temporário", None),
    ("N1", "Santo Inácio de Antioquia", "Não tenhais Jesus Cristo na boca, desejando, ao mesmo tempo, o mundo.", None),
    ("N2", "Santo Inácio de Antioquia", "Tenhais Jesus Cristo na boca, desejando, ao mesmo tempo, o mundo.", None),
    ("C3", "São Cipriano de Cartago", "Não pode ter Deus por Pai quem não tem a Igreja por Mãe", None),
    ("C4", "São Cipriano de Cartago", "Pode ter Deus por Pai quem não tem a Igreja por Mãe", None),
    ("C1", "São Cipriano de Cartago", "Não pode já ter Deus por Pai quem não tem a Igreja por Mãe", None),
    ("C2", "São Cipriano de Cartago", "Pode já ter Deus por Pai quem não tem a Igreja por Mãe", None),
    ("E1", "São Clemente de Roma", "Não se trata de uma pergunta retórica", None),
    ("E2", "São Clemente de Roma", "Se trata de uma pergunta retórica", None),
    ("EX1", "São Clemente de Roma", "Cristo está entre os humildes, e não entre aqueles que se sobrepõem ao seu rebanho.", "Português"),
    ("EX2", "Santo Irineu de Lião", "Lêem coisas que não foram escritas e, como se costuma dizer, trançando cordas com areia.", "Português"),
    ("T1", "Santo Tomás de Aquino", "A graça não destrói a natureza, mas a aperfeiçoa", None),
    ("T2", "Santo Tomás de Aquino", "A graça destrói a natureza, mas a aperfeiçoa", None),
    ("T3", "Santo Tomás de Aquino", "A graça destrói a natureza", None),
    ("I1", "Santo Inácio de Antioquia", "Sou trigo de Deus e sou moído pelos dentes das feras", None),
    ("I2", "Santo Inácio de Antioquia", "Sou trigo de Deus, e serei moído pelos dentes das feras", None),
    ("A1", "Santo Agostinho", "Ama e faz o que quiseres", None),
    ("A2", "Santo Agostinho", "Ama e faz o que quiseres com o dinheiro dos outros", None),
    ("A3", "Santo Agostinho", "Ninguém pode amar algo totalmente desconhecido", None),
    ("A4", "Santo Agostinho", "Podemos amar o que não conhecemos", None),
    ("M1", "Santo Agostinho", "Imortal é a alma", None),
    ("M2", "Santo Agostinho", "Mortal é a alma", None),
    ("D1", "Santo Agostinho", "Cristo escolheu 12 apóstolos", None),
    ("D2", "Santo Agostinho", "Cristo escolheu 13 apóstolos", None),
    ("H1", "Santo Agostinho", "O amor não destrói a esperança", None),
    ("H2", "Santo Agostinho", "Destrói a esperança", None),
)


def read_only_verifier():
    with SessionLocal() as db:
        if db.scalar(text("SHOW transaction_read_only")) != "on":
            raise RuntimeError("Use a read-only database connection for this review.")
    # Normal initialization can backfill the catalog or change index settings.
    service = object.__new__(VerificationService)
    service.text_search = object.__new__(TextSearchClient)
    service.text_search.es = Elasticsearch([settings.elasticsearch_url])
    semantic = object.__new__(SemanticSearchClient)
    semantic._chroma_path = settings.chroma_path
    semantic.collection = semantic.delta_collection = semantic._chroma_client = None
    service.semantic_search = semantic
    service.scorer = CombinedScorer()
    service.classifier = DeterministicClassifier()
    service.explainer = ResultExplainer()
    return service


def run():
    service = read_only_verifier()
    for case_id, author, quote, language in QUERIES:
        request = VerifyCitationRequest(quote=quote, attributed_to=author, language=language)
        result = service.verify(request)
        print(json.dumps({"id": case_id, **result.model_dump(mode="json")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    run()
