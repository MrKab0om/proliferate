from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from .. import mtgjson_sync
from ..db import SessionLocal, get_db
from ..schemas import SyncStatus

router = APIRouter(prefix="/api/sync", tags=["sync"])


def _run_sync_job(force: bool) -> None:
    db = SessionLocal()
    try:
        mtgjson_sync.run_sync(db, force=force)
    finally:
        db.close()


@router.get("/status", response_model=SyncStatus)
def sync_status(db: Session = Depends(get_db)):
    row = mtgjson_sync.get_sync_meta(db)
    return SyncStatus.model_validate(row, from_attributes=True)


@router.post("/run")
def trigger_sync(background_tasks: BackgroundTasks, force: bool = False, db: Session = Depends(get_db)):
    row = mtgjson_sync.get_sync_meta(db)
    if row.status == "syncing":
        return {"started": False, "reason": "A sync is already in progress."}
    background_tasks.add_task(_run_sync_job, force)
    return {"started": True}
