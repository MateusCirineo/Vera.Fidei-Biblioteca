import datetime
from typing import Literal

from pydantic import BaseModel, Field


class VerifyCitationRequest(BaseModel):
    quote: str = Field(..., min_length=3)
    attributed_to: str = Field(..., min_length=2)
    language: str | None = None


class MatchReference(BaseModel):
    """Proveniência da ocorrência, inclusive em fontes secundárias."""
    collection: str
    volume: int | None = None
    column_start: int | None = None
    column_end: int | None = None
    chapter_or_section: str | None = None
    pdf_page: int | None = None
    visual_anchor: str | None = None
    # Proveniência completa da versão
    edition_label: str | None = None
    source_label: str | None = None
    language: str | None = None
    editor: str | None = None
    translator: str | None = None
    is_primary_source: bool = True
    # Navegação no PDF
    pdf_file_id: int | None = None
    text_basis: Literal["visual_transcription", "pdf_text", "source_text", "unverified_index"] | None = None
    wording_match: Literal["literal", "normalized", "variant", "translation"] | None = None


class VerificationUsage(BaseModel):
    plan: str
    limit: int | None = None
    used: int
    remaining: int | None = None
    period_start: datetime.datetime
    resets_at: datetime.datetime
    reset_seconds: int
    percent_used: float
    threshold: str | None = None
    message: str | None = None
    blocked: bool = False


class RelatedPassage(BaseModel):
    """Trecho para conferência, sem valor de confirmação da frase consultada."""
    kind: Literal["partial", "context"]
    work: str
    excerpt: str
    pdf_file_id: int | None = None
    pdf_page: int | None = None


class VerifyCitationResponse(BaseModel):
    status_code: str
    label: str
    confidence: str
    author: str | None = None
    work: str | None = None
    reference: MatchReference | None = None
    related_passage: RelatedPassage | None = None
    original_language: str | None = None
    source_version: str | None = None
    matched_excerpt: str | None = None
    context_before: str | None = None
    context_after: str | None = None
    explanation: str | None = None
    matched_translation: str | None = None
    translation_language: str | None = None
    translation_fidelity: str | None = None
    translator: str | None = None
    translation_edition: str | None = None
    variant_analysis: str | None = None
    history_id: int | None = None
    quota: VerificationUsage | None = None
