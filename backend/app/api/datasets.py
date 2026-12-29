import uuid

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.schemas import (
    DatasetDetail,
    DatasetImportResponse,
    DatasetSummary,
    ImportExecuteRequest,
    ImportPreviewRequest,
    ImportPreviewResponse,
)
from app.services import dataset as dataset_service
from app.services import ingestion as ingestion_service
from app.services.dataset import (
    PROJECT_ROOT,
    UPLOAD_DIR,
    DatasetDatabaseError,
    DatasetStorageError,
    DatasetValidationError,
)
from app.services.ingestion import (
    IngestionConflictError,
    IngestionDatasetNotFoundError,
    IngestionExecutionError,
    IngestionFileNotFoundError,
    IngestionValidationError,
)

router = APIRouter(
    prefix="/api/datasets",
    tags=["Datasets"]
)

MAX_FILE_SIZE = settings.MAX_UPLOAD_SIZE_BYTES
UPLOAD_CHUNK_SIZE = 64 * 1024  # 64 KB


async def _read_upload_with_limit(file: UploadFile, max_bytes: int) -> bytes:
    """Stream uploaded file in bounded chunks, aborting immediately if max_bytes is exceeded."""
    buffer = bytearray()
    while True:
        chunk = await file.read(min(UPLOAD_CHUNK_SIZE, max_bytes + 1 - len(buffer)))
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            limit_mb = max_bytes // (1024 * 1024)
            detail = (
                f"File size must not exceed {limit_mb} MB"
                if limit_mb >= 1
                else f"File size must not exceed {max_bytes} bytes"
            )
            raise HTTPException(status_code=413, detail=detail)
    return bytes(buffer)


@router.post("/inspect")
async def inspect_csv(file: UploadFile = File(...)):
    # 1. Validate filename
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Only CSV files are allowed"
        )

    try:
        # 2. Read contents up to max size + 1
        contents = await file.read(MAX_FILE_SIZE + 1)

        # 3. Check file size
        if len(contents) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail="File size must not exceed 10 MB"
            )

        # 4. Check whether file is empty
        if not contents:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty"
            )

        # 5. Delegate CSV parsing and profiling to service
        try:
            return dataset_service.inspect_dataset(contents, file.filename)
        except DatasetValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    finally:
        await file.close()


@router.post("/upload", response_model=DatasetDetail, status_code=201)
async def upload_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    # 1. Validate filename extension and length
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Only CSV files are allowed"
        )

    if len(file.filename) > 255:
        raise HTTPException(
            status_code=400,
            detail="Filename must not exceed 255 characters"
        )

    try:
        # 2. Stream contents with bounded size enforcement
        contents = await _read_upload_with_limit(file, MAX_FILE_SIZE)

        if not contents:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty"
            )

        # 3. Delegate parsing, storage, and persistence to service
        try:
            return dataset_service.create_dataset(
                db=db,
                contents=contents,
                filename=file.filename,
                upload_dir=UPLOAD_DIR,
                project_root=PROJECT_ROOT,
            )
        except DatasetValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except DatasetStorageError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        except DatasetDatabaseError as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    finally:
        await file.close()


@router.get("/", response_model=list[DatasetSummary])
def list_datasets(db: Session = Depends(get_db)):
    try:
        return dataset_service.list_datasets(db)
    except DatasetDatabaseError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{dataset_id}", response_model=DatasetDetail)
def get_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db)
):
    try:
        dataset = dataset_service.get_dataset(db, dataset_id)
    except DatasetDatabaseError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if dataset is None:
        raise HTTPException(
            status_code=404,
            detail="Dataset not found"
        )
    return dataset


@router.post("/{dataset_id}/import/preview", response_model=ImportPreviewResponse)
def preview_dataset_import(
    dataset_id: uuid.UUID,
    payload: ImportPreviewRequest = Body(default_factory=ImportPreviewRequest),
    db: Session = Depends(get_db),
):
    try:
        return ingestion_service.preview_dataset_import(
            db,
            dataset_id=dataset_id,
            table_name=payload.table_name,
            column_overrides=payload.column_overrides,
            project_root=PROJECT_ROOT,
        )
    except (IngestionDatasetNotFoundError, IngestionFileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{dataset_id}/import", response_model=DatasetImportResponse, status_code=201)
def execute_dataset_import(
    dataset_id: uuid.UUID,
    payload: ImportExecuteRequest = Body(default_factory=ImportExecuteRequest),
    db: Session = Depends(get_db),
):
    try:
        return ingestion_service.execute_dataset_import(
            db,
            dataset_id=dataset_id,
            table_name=payload.table_name,
            column_overrides=payload.column_overrides,
            project_root=PROJECT_ROOT,
        )
    except (IngestionDatasetNotFoundError, IngestionFileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except IngestionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except IngestionExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{dataset_id}/imports", response_model=list[DatasetImportResponse])
def list_dataset_imports(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return ingestion_service.list_dataset_imports(db, dataset_id)
    except IngestionDatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{dataset_id}/imports/{import_id}", response_model=DatasetImportResponse)
def get_dataset_import(
    dataset_id: uuid.UUID,
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return ingestion_service.get_dataset_import(db, dataset_id, import_id)
    except IngestionDatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
