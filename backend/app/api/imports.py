"""Transaction import endpoints + reusable mapping profiles + example CSV."""

import io
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.imports.csv_import import (
    CsvMappingConfig,
    guess_field_mapping,
    parse_csv_bytes,
    preview_rows,
)
from app.imports.pdf_import import (
    STATEMENT_HEADERS,
    parse_statement_bytes,
    statement_to_rows,
)
from app.logging_conf import get_logger
from app.models.entities import User
from app.models.imports import ImportBatch, ImportMapping
from app.schemas.common import Message
from app.schemas.transactions import (
    ImportBatchOut,
    ImportCommitRequest,
    ImportMappingCreate,
    ImportMappingOut,
    ImportPreviewRequest,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.import_sessions import (
    HARD_ROW_LIMIT,
    ImportSessionError,
    create_session,
    discard_session,
    load_session,
    sweep_expired,
)
from app.services.imports import (
    commit_csv_import,
    commit_csv_session,
    delete_import_batch,
    save_import_mapping,
)

log = get_logger("pecunia.imports.api")
router = APIRouter(prefix="/imports", tags=["imports"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


@router.post("/parse")
async def parse_upload(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (max 25 MB)")
    name = (file.filename or "").lower()

    if name.endswith(".pdf"):
        # A statement PDF has no columns to map, so the parser hands back a
        # three-column table plus what it could verify about the statement itself.
        try:
            statement = parse_statement_bytes(content)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        rows = statement_to_rows(statement)
        if not rows:
            raise HTTPException(
                422,
                "No transactions found in this statement. " + " ".join(statement.warnings),
            )
        return {
            "file_name": file.filename,
            "format": "statement",
            "headers": STATEMENT_HEADERS,
            "delimiter": "pdf",
            "total_rows": len(rows),
            "rows": rows,
            "guessed_mapping": {
                "date": "date",
                "authorized_date": None,
                "description": "description",
                "payee": None,
                "amount": "amount",
                "debit": None,
                "credit": None,
                "category": None,
                "external_id": None,
                "currency": None,
            },
            "statement": statement.summary(),
        }

    if not name.endswith((".csv", ".txt")):
        raise HTTPException(400, "Only CSV and PDF statement files are supported")
    result = parse_csv_bytes(content)
    if not result.headers:
        raise HTTPException(400, "CSV appears to be empty")
    if result.total_rows > HARD_ROW_LIMIT:
        raise HTTPException(
            413,
            f"This file has {result.total_rows:,} rows; the limit is {HARD_ROW_LIMIT:,}."
            " Nothing was imported — split the statement into smaller files.",
        )
    # Keep the bytes server-side so commit reads the file instead of a row
    # array the browser had to materialise and POST back.
    sweep_expired()
    session = create_session(
        household_id=user.household_id,
        file_name=file.filename or "",
        content=content,
        delimiter=result.delimiter,
        headers=result.headers,
        total_rows=result.total_rows,
    )
    return {
        "file_name": file.filename,
        "format": "csv",
        "headers": result.headers,
        "delimiter": result.delimiter,
        "total_rows": result.total_rows,
        "rows": result.rows,  # preview rows (up to 500)
        "truncated": result.truncated,
        "session_token": session.token,
        "guessed_mapping": guess_field_mapping(result.headers),
    }


@router.post("/preview")
def preview(
    payload: ImportPreviewRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    config = CsvMappingConfig(**payload.config)
    return preview_rows(payload.headers, payload.rows, config, user.household_id, db)


@router.post("/commit", response_model=ImportBatchOut, status_code=201)
def commit(
    payload: ImportCommitRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> ImportBatchOut:
    enforce_csrf(request)
    config = CsvMappingConfig(**payload.config)
    if not config.account_id:
        raise HTTPException(400, "A target account is required")
    if not payload.session_token and not payload.rows:
        raise HTTPException(400, "No import session or rows supplied")
    if payload.session_token:
        try:
            session = load_session(payload.session_token, user.household_id)
        except ImportSessionError as exc:
            raise HTTPException(404, str(exc)) from exc
        if session.total_rows > HARD_ROW_LIMIT:
            raise HTTPException(
                413,
                f"This file has {session.total_rows:,} rows; the limit is {HARD_ROW_LIMIT:,}."
                " Nothing was imported.",
            )
        try:
            batch = commit_csv_session(
                db,
                household_id=user.household_id,
                user=user,
                session=session,
                config=config,
            )
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from exc
        finally:
            discard_session(payload.session_token)
        return ImportBatchOut.model_validate(batch)
    batch = commit_csv_import(
        db,
        household_id=user.household_id,
        user=user,
        file_name=payload.file_name,
        config=config,
        rows=payload.rows,
    )
    return ImportBatchOut.model_validate(batch)


@router.get("/batches", response_model=list[ImportBatchOut])
def list_batches(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[ImportBatchOut]:
    return list(db.scalars(
        select(ImportBatch)
        .where(ImportBatch.household_id == user.household_id)
        .order_by(ImportBatch.created_at.desc())
        .limit(100)
    ).all())


@router.delete("/batches/{batch_id}", response_model=Message)
def rollback_batch(
    batch_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    try:
        delete_import_batch(db, user.household_id, str(batch_id))
    except ValueError as err:
        raise HTTPException(404, "Batch not found") from err
    return Message(detail="batch removed along with its imported transactions")


# ---- Reusable mappings ----------------------------------------------------------

@router.get("/mappings", response_model=list[ImportMappingOut])
def list_mappings(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[ImportMappingOut]:
    return list(db.scalars(
        select(ImportMapping).where(ImportMapping.household_id == user.household_id)
    ).all())


@router.post("/mappings", response_model=ImportMappingOut, status_code=201)
def create_mapping(
    payload: ImportMappingCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> ImportMappingOut:
    enforce_csrf(request)
    config = CsvMappingConfig(**payload.config)
    mapping = save_import_mapping(
        db,
        household_id=user.household_id,
        user=user,
        name=payload.name,
        config=config,
        mapping_id=str(payload.mapping_id) if payload.mapping_id else None,
    )
    return ImportMappingOut.model_validate(mapping)


@router.delete("/mappings/{mapping_id}", response_model=Message)
def delete_mapping(
    mapping_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    mapping = db.get(ImportMapping, mapping_id)
    if mapping is None or mapping.household_id != user.household_id:
        raise HTTPException(404, "Mapping not found")
    db.delete(mapping)
    db.commit()
    return Message(detail="mapping deleted")


# ---- Example CSV -------------------------------------------------------------------

EXAMPLE_CSV = (
    "Date,Description,Amount,Category\n"
    "2026-01-15,ACME CORP PAYROLL,2600.00,Income\n"
    "2026-01-16,SAFEWAY GROCERY,-87.43,Groceries\n"
    "2026-01-17,COMCAST INTERNET,-79.99,Utilities\n"
    "2026-01-18,STARBUCKS,-5.75,Dining Out\n"
    "2026-01-19,TRANSFER TO SAVINGS,-800.00,Internal Transfer\n"
)


@router.get("/example.csv")
def example_csv() -> StreamingResponse:
    return StreamingResponse(
        io.BytesIO(EXAMPLE_CSV.encode()),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="pecunia-example.csv"'},
    )
