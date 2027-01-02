from pathlib import Path
import tempfile
import uuid

from fastapi import APIRouter, Body, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_analyst_or_admin
from app.config import settings
from app.database import get_db
from app.models.auth import User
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
from app.services.security import record_audit_event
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


async def _stream_upload_to_temp_file(
    file: UploadFile,
    upload_dir: Path,
    max_bytes: int,
) -> tuple[Path, int]:
    """
    Stream an uploaded file directly to a temporary file on disk in bounded chunks,
    enforcing max_bytes while receiving data without buffering the full file in memory.
    """
    try:
        upload_dir.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(
            mode="wb",
            dir=upload_dir,
            prefix=".upload_",
            suffix=".tmp",
            delete=False,
        )
        temp_path = Path(tmp.name)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Failed to store uploaded CSV file",
        ) from exc

    total_bytes = 0
    cleanup_temp = True
    try:
        with tmp:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    limit_mb = max_bytes // (1024 * 1024)
                    detail = (
                        f"File size must not exceed {limit_mb} MB"
                        if limit_mb >= 1
                        else f"File size must not exceed {max_bytes} bytes"
                    )
                    raise HTTPException(status_code=413, detail=detail)
                tmp.write(chunk)

        if total_bytes == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty",
            )

        cleanup_temp = False
        return temp_path, total_bytes
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Failed to store uploaded CSV file",
        ) from exc
    finally:
        if cleanup_temp:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass


@router.post("/inspect")
async def inspect_csv(
    file: UploadFile = File(...),
    _current_user: User = Depends(require_analyst_or_admin),
):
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
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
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
        # 2. Stream uploaded file directly to a temporary file on disk
        temp_path, _ = await _stream_upload_to_temp_file(file, UPLOAD_DIR, MAX_FILE_SIZE)

        # 3. Validate, profile, atomically promote, and persist metadata
        try:
            return dataset_service.create_dataset_from_file(
                db=db,
                temp_file_path=temp_path,
                filename=file.filename,
                upload_dir=UPLOAD_DIR,
                project_root=PROJECT_ROOT,
                owner_id=current_user.id,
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
def list_datasets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return dataset_service.list_datasets(db, owner_id=current_user.id)
    except DatasetDatabaseError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{dataset_id}", response_model=DatasetDetail)
def get_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        dataset = dataset_service.get_dataset(db, dataset_id, owner_id=current_user.id)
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
    current_user: User = Depends(require_analyst_or_admin),
):
    if dataset_service.get_dataset(db, dataset_id, owner_id=current_user.id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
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
    current_user: User = Depends(require_analyst_or_admin),
):
    if dataset_service.get_dataset(db, dataset_id, owner_id=current_user.id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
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
    current_user: User = Depends(get_current_user),
):
    if dataset_service.get_dataset(db, dataset_id, owner_id=current_user.id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    try:
        return ingestion_service.list_dataset_imports(db, dataset_id)
    except IngestionDatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.delete("/{dataset_id}", status_code=204)
def delete_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        deleted = dataset_service.delete_dataset(
            db,
            dataset_id,
            owner_id=current_user.id,
            project_root=PROJECT_ROOT,
        )
    except DatasetDatabaseError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not deleted:
        raise HTTPException(status_code=404, detail="Dataset not found")

    record_audit_event(
        db,
        event_type="resource_deleted",
        actor_user_id=current_user.id,
        resource_type="dataset",
        resource_id=str(dataset_id),
        success=True,
        ip_address=request.client.host if request.client else None,
    )
    return None


@router.get("/{dataset_id}/imports/{import_id}", response_model=DatasetImportResponse)
def get_dataset_import(
    dataset_id: uuid.UUID,
    import_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if dataset_service.get_dataset(db, dataset_id, owner_id=current_user.id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    try:
        return ingestion_service.get_dataset_import(db, dataset_id, import_id)
    except IngestionDatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except IngestionExecutionError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.delete("/{dataset_id}", status_code=204)
def delete_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        deleted = dataset_service.delete_dataset(
            db,
            dataset_id,
            owner_id=current_user.id,
            project_root=PROJECT_ROOT,
        )
    except DatasetDatabaseError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if not deleted:
        raise HTTPException(status_code=404, detail="Dataset not found")

    record_audit_event(
        db,
        event_type="resource_deleted",
        actor_user_id=current_user.id,
        resource_type="dataset",
        resource_id=str(dataset_id),
        success=True,
        ip_address=request.client.host if request.client else None,
    )
    return None
