"""Exercise the public HTTP contract without using an API key, an index or a real account."""
import json
import os
import subprocess
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from models.database import Base, User, VerificationHistory
from schemas.citation import MatchReference, VerifyCitationResponse

PATH = "/api/v1/verificar"
REQUEST = {"citacao": "Sou trigo de Deus", "autor": "Santo Inácio de Antioquia"}


@pytest.fixture
def public_api():
    # Load the router without running the verifier's startup migrations or
    # replacing the service used by other tests in this process.
    path = Path(__file__).resolve().parents[1] / "api" / "routes" / "api_v1.py"
    spec = spec_from_file_location("test_public_router", path)
    route = module_from_spec(spec)
    service = Mock()
    with patch("services.verification_service.VerificationService", return_value=service):
        spec.loader.exec_module(route)

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[User.__table__, VerificationHistory.__table__])
    route.SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    user = User(id=1, email="test@example.invalid", name="Test", password_hash="unused", plan="magisterio")
    with route.SessionLocal() as db:
        db.add_all([user, User(id=2, email="second@example.invalid", name="Other", password_hash="unused")])
        db.add(VerificationHistory(user_id=2, citation_text="Another account"))
        db.commit()
    service.verify.return_value = VerifyCitationResponse(
        status_code="CONFIRMADA_EXATA", label="Confirmada (exata)", confidence="Alta",
        author=REQUEST["autor"], work="Cartas", matched_excerpt=REQUEST["citacao"],
        context_before="Início.", context_after="Continuação.",
        reference=MatchReference(collection="PT", pdf_file_id=10, pdf_page=26, language="pt"),
    )
    app = FastAPI()
    app.include_router(route.router, prefix="/api/v1")
    app.dependency_overrides[route.require_vf_api_key] = lambda: user
    try:
        with TestClient(app) as client:
            yield client, route
    finally:
        engine.dispose()


def test_quota_counts_this_account_and_includes_the_new_entry(public_api):
    client, route = public_api
    for used in (1, 2):
        result = client.post(PATH, json=REQUEST)
        assert result.status_code == 200
        data = result.json()
        quota = data["quota"]
        assert quota["used"] == used
        assert quota["plan"] == "magisterio"
        assert quota["limit"] is None and quota["remaining"] is None
        assert not quota["blocked"] and quota["reset_seconds"] > 0
        assert quota["period_start"] < quota["resets_at"]
    with route.SessionLocal() as db:
        rows = db.query(VerificationHistory).filter_by(user_id=1).all()
        assert len(rows) == 2
        assert all(row.status_code == "CONFIRMADA_EXATA" and row.attributed_to == REQUEST["autor"] for row in rows)
        assert json.loads(rows[0].reference_json)["collection"] == "PT"


@pytest.mark.parametrize("stored,public", [("PT", ""), (" pt ", ""), ("PL", "PL"), ("PG", "PG"), ("MAG", "MAG")])
def test_public_collection_keeps_the_storage_metadata_intact(public_api, stored, public):
    client, route = public_api
    result = route._service.verify.return_value
    result.reference.collection = stored
    ref = client.post(PATH, json=REQUEST).json()["reference"]
    assert ref["collection"] == public
    assert ref["column_start"] is None and ref["column_end"] is None
    assert ref["pdf_page"] == 26
    assert result.reference.collection == stored


def test_unavailable_search_does_not_record_usage(public_api):
    client, route = public_api
    route._service.verify.return_value.status_code = "BUSCA_INDISPONIVEL"
    assert client.post(PATH, json=REQUEST).status_code == 503
    with route.SessionLocal() as db:
        assert not db.query(VerificationHistory).filter_by(user_id=1).count()


def test_missing_passage_still_returns_usage(public_api):
    client, route = public_api
    route._service.verify.return_value = VerifyCitationResponse(
        status_code="NAO_ENCONTRADA", label="Não encontrada", confidence="Nenhuma",
    )
    data = client.post(PATH, json={"citacao": REQUEST["citacao"]}).json()
    assert data["reference"] is None and data["quota"]["used"] == 1
    assert route._service.verify.call_args.args[0].attributed_to == "Desconhecido"


def test_accounting_failure_does_not_invent_usage_or_drop_the_verdict(public_api):
    client, route = public_api
    with patch.object(route, "SessionLocal", side_effect=RuntimeError("offline")):
        data = client.post(PATH, json=REQUEST).json()
    assert data["status_code"] == "CONFIRMADA_EXATA" and data["quota"] is None


def test_quota_failure_does_not_retry_or_discard_an_already_committed_entry(public_api):
    client, route = public_api
    with patch.object(route, "get_verification_usage", side_effect=RuntimeError("offline")):
        data = client.post(PATH, json=REQUEST).json()
    assert data["status_code"] == "CONFIRMADA_EXATA" and data["quota"] is None
    with route.SessionLocal() as db:
        assert db.query(VerificationHistory).filter_by(user_id=1).count() == 1


def test_debate_smart_offline(public_api):
    """Opt-in consumer test. No copy of the other project is checked into this repository."""
    root = os.environ.get("DEBATE_SMART_DIR")
    if not root:
        pytest.skip("Set DEBATE_SMART_DIR to run the real consumer offline")
    client, route = public_api
    result = route._service.verify.return_value
    replies = [client.post(PATH, json=REQUEST).json()]
    for code in ("CITADA_EM_TEXTO_SECUNDARIO", "CITADA_POR_OUTRO_AUTOR",
                 "ATRIBUICAO_NAO_VERIFICAVEL", "ATRIBUICAO_DUVIDOSA"):
        result.status_code = code
        result.reference.is_primary_source = code.startswith("ATRIBUICAO_")
        result.author = "Outro autor" if result.reference.is_primary_source else None
        result.label, result.confidence = "Teste de autoria", "Baixa"
        replies.append(client.post(PATH, json=REQUEST).json())
    result.status_code, result.label, result.confidence = "TRADUCAO_FIEL", "Tradução fiel", "Alta"
    result.reference.is_primary_source = True
    result.author = "São Cipriano de Cartago"
    result.work = "De unitate ecclesiae"
    result.translation_language = "pt"
    result.matched_translation = "Não pode ter Deus por Pai quem não tem a Igreja por Mãe"
    for language, text in [("la", "Habere non potest Deum patrem qui ecclesiam non habet matrem."),
                           ("grc", "Κύριε, ἐλέησον.")]:
        if language == "grc":
            result.author, result.work = "Autor de teste", "Exemplo de transporte em grego"
            result.matched_translation = "Senhor, tem piedade."
        result.matched_excerpt = text
        result.reference.language = language
        replies.append(client.post(PATH, json={"citacao": result.matched_translation}).json())
    script = Path(__file__).with_name("debate_smart_contract.mjs")
    subprocess.run(["node", str(script), str(Path(root).resolve())], input=json.dumps(replies),
                   text=True, encoding="utf-8", check=True, timeout=30)
