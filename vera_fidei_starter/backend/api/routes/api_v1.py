from __future__ import annotations

import hashlib
import logging

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from core.api_key_auth import require_vf_api_key
from core.verification_quota import get_verification_usage
from models.database import SessionLocal, ApiKey, User, VerificationHistory
from schemas.citation import VerifyCitationRequest, VerifyCitationResponse
from services.verification_service import VerificationService

router = APIRouter()
_service = VerificationService()
logger = logging.getLogger(__name__)


class VerifyPublicRequest(BaseModel):
    citacao: str = Field(..., min_length=3)
    autor: str | None = None


@router.post("/verificar", response_model=VerifyCitationResponse)
def verificar_publica(
    payload: VerifyPublicRequest,
    current_user: User = Depends(require_vf_api_key),
) -> dict:
    request = VerifyCitationRequest(
        quote=payload.citacao,
        attributed_to=payload.autor or "Desconhecido",
    )
    result = _service.verify(request)
    if result.status_code == "BUSCA_INDISPONIVEL":
        raise HTTPException(status_code=503, detail=result.explanation)

    try:
        ref_json = result.reference.model_dump_json() if result.reference else None
        entry = VerificationHistory(
            user_id=current_user.id,
            citation_text=payload.citacao,
            attributed_to=payload.autor,
            status_code=result.status_code,
            label=result.label,
            confidence=result.confidence,
            author=result.author,
            work=result.work,
            reference_json=ref_json,
            matched_excerpt=result.matched_excerpt,
            explanation=result.explanation,
            response_json=result.model_dump_json(),
        )
        with SessionLocal() as db:
            db.add(entry)
            db.commit()
            # Count the committed verification, not requests made with this key.
            # Failure to read the counter must not result in another history write.
            quota = get_verification_usage(db, current_user)
            result = result.model_copy(update={"quota": quota})
    except Exception:
        logger.exception("Falha no histórico ou na cota da API pública para user_id=%s", current_user.id)

    response = result.model_dump()
    # PT is an internal catalog tag. Keep it for history and other consumers.
    if result.reference and result.reference.collection.strip().upper() == "PT":
        response["reference"]["collection"] = ""
    return response


@router.get("/status")
def api_status(
    current_user: User = Depends(require_vf_api_key),
    x_vf_api_key: str = Header(default=""),
) -> dict:
    usage_count = 0
    if x_vf_api_key:
        key_hash = hashlib.sha256(x_vf_api_key.encode()).hexdigest()
        with SessionLocal() as db:
            api_key = (
                db.query(ApiKey)
                .filter(ApiKey.key_hash == key_hash, ApiKey.user_id == current_user.id)
                .first()
            )
            if api_key:
                usage_count = api_key.usage_count
    return {
        "status": "ok",
        "plan": current_user.plan,
        "usage_count": usage_count,
    }
