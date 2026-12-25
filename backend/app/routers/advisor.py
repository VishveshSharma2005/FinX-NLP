"""Personalised guidance and comparison of loan offers.

Endpoints:

* ``GET  /advisor/library`` -- the agreements available to compare: the synthetic
  samples in ``corpus/samples`` and anything already uploaded. Entries whose
  filename or title names a known lender are flagged ``real_bank_document``;
  none ship with the repository, so the flag only applies to uploads.
* ``POST /advisor/library/ingest`` -- read a sample agreement through the same
  pipeline as an upload, so it can be compared and also asked about in chat.
* ``POST /advisor/assess`` -- the report: affordability against the borrower's
  figures, key terms quoted from each agreement, the comparison and guidance.
  Deterministic, and fast.
* ``POST /advisor/narrate`` -- the same request, plus a short model-written
  narrative verified against the report's facts. Separate, so the report is on
  screen while the model is still writing.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.advisor.narrate import narrate
from app.advisor.report import OptionInput, build_report, lender_from
from app.advisor.schemas import ProfileIn
from app.config import Settings, get_settings
from app.core.deps import get_llm_provider
from app.db.documents import DocumentStore
from app.rag.ingest import MEDIA_TYPES
from app.routers.chat import manifest
from app.routers.documents import UploadResponse, get_store, ingest_bytes

router = APIRouter(prefix="/advisor", tags=["advisor"])

# Scanned samples need OCR and take a minute or more; the library says so.
SLOW_BYTES = 3 * 1024 * 1024


class OptionIn(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    document_id: str | None = None
    version: int | None = None
    annual_rate: float = Field(ge=0, le=60)
    fees: float | None = Field(default=None, ge=0, le=100_000_000)
    rate_type: Literal["fixed", "floating", "unknown"] = "unknown"


class AssessRequest(BaseModel):
    principal: float = Field(gt=0, le=1_000_000_000)
    months: int = Field(gt=0, le=600)
    profile: ProfileIn
    options: list[OptionIn] = Field(min_length=1, max_length=4)
    question: str = Field(default="", max_length=2000)


class IngestRequest(BaseModel):
    filename: str


def _options(request: AssessRequest, store: DocumentStore) -> list[OptionInput]:
    options = []
    for option in request.options:
        document = None
        if option.document_id:
            document = (
                store.get(option.document_id, option.version)
                if option.version is not None
                else store.latest(option.document_id)
            )
            if document is None:
                raise HTTPException(
                    status_code=404, detail=f"No document {option.document_id} is held."
                )
        options.append(
            OptionInput(
                label=option.label,
                document=document,
                annual_rate=Decimal(str(option.annual_rate)),
                fees=None if option.fees is None else Decimal(str(option.fees)),
                rate_type=option.rate_type,
            )
        )
    return options


def _report(request: AssessRequest, settings: Settings, store: DocumentStore) -> dict:
    return build_report(
        _options(request, store),
        principal=request.principal,
        months=request.months,
        profile=request.profile.to_profile(),
        today=date.today(),
        manifest=manifest(settings),
    )


@router.get("/library")
def library(
    settings: Settings = Depends(get_settings),
    store: DocumentStore = Depends(get_store),
) -> list[dict]:
    held = {}
    for document in store.list_all():
        held.setdefault(document.filename, document)

    entries: list[dict] = []
    directory = settings.sample_corpus_dir
    samples = (
        sorted(p for p in directory.glob("*") if p.is_file() and p.suffix.lower() in MEDIA_TYPES)
        if directory.exists()
        else []
    )

    for path in samples:
        document = held.pop(path.name, None)
        lender = lender_from(path.name, document.title if document else None)
        entries.append(
            {
                "filename": path.name,
                "source": "sample",
                "lender": lender,
                "real_bank_document": lender is not None,
                "size_bytes": path.stat().st_size,
                "slow": path.stat().st_size > SLOW_BYTES,
                "document_id": document.document_id if document else None,
                "version": document.version if document else None,
                "title": document.title if document else None,
                "loan_type": document.metadata.loan_type.value
                if document and document.metadata.loan_type
                else None,
            }
        )

    # Uploaded documents that did not come from the sample folder.
    for filename, document in held.items():
        entries.append(
            {
                "filename": filename,
                "source": "uploaded",
                "lender": lender_from(filename, document.title),
                "real_bank_document": lender_from(filename, document.title) is not None,
                "size_bytes": None,
                "slow": False,
                "document_id": document.document_id,
                "version": document.version,
                "title": document.title,
                "loan_type": document.metadata.loan_type.value
                if document.metadata.loan_type
                else None,
            }
        )
    return entries


@router.post("/library/ingest", response_model=UploadResponse)
async def ingest_sample(
    request: IngestRequest,
    settings: Settings = Depends(get_settings),
    store: DocumentStore = Depends(get_store),
) -> UploadResponse:
    directory = settings.sample_corpus_dir.resolve()
    path = (directory / request.filename).resolve()
    # Only files directly inside the sample folder: never a path the caller builds.
    if path.parent != directory or not path.is_file():
        raise HTTPException(status_code=404, detail="No such sample agreement.")
    return await ingest_bytes(
        path.read_bytes(), path.name, document_id=None, settings=settings, store=store
    )


@router.post("/assess")
def assess_offers(
    request: AssessRequest,
    settings: Settings = Depends(get_settings),
    store: DocumentStore = Depends(get_store),
) -> dict:
    return _report(request, settings, store)


@router.post("/narrate")
async def narrate_offers(
    request: AssessRequest,
    settings: Settings = Depends(get_settings),
    store: DocumentStore = Depends(get_store),
) -> dict:
    report = _report(request, settings, store)
    result = await narrate(
        report["facts"], provider=get_llm_provider(settings), question=request.question
    )
    return {
        "text": result.text,
        "stripped": result.stripped,
        "provider": result.provider,
        "model": result.model,
        "error": result.error,
        "facts": report["facts"],
    }
