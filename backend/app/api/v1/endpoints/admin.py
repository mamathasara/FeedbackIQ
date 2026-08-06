import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import require_admin
from app.db.models.feedback import Feedback
from app.db.models.prediction import AIPrediction
from app.db.models.upload import Upload
from app.db.models.user import User
from app.db.session import get_db
from app.prompts import classifier_prompt
from app.repositories import feedback_repo, prediction_repo, upload_repo, user_repo
from app.schemas.auth import UserOut
from app.schemas.feedback import FeedbackOut, PredictionOut
from app.schemas.upload import UploadOut
from app.services import ai_service, dashboard_service, ml_classifier_service

router = APIRouter(prefix="/admin", tags=["admin"])
settings = get_settings()


@router.get("/users", response_model=list[UserOut])
def list_users(
    limit: int = 100, offset: int = 0, db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    return user_repo.list_all(db, limit=limit, offset=offset)


@router.post("/users/{user_id}/approve", response_model=UserOut)
def approve_user(user_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    user = user_repo.get(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user_repo.approve(db, user)


@router.post("/users/{user_id}/reject", response_model=UserOut)
def reject_user(user_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    user = user_repo.get(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user_repo.reject(db, user)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: uuid.UUID, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Permanently removes a user and everything they own — works regardless of
    approval status, so an admin can delete someone well after approving them."""
    if user_id == admin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete your own account.")
    user = user_repo.get(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user_repo.delete(db, user_id)


@router.get("/usage")
def usage_stats(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    total_users = db.scalar(select(func.count(User.id)))
    total_uploads = db.scalar(select(func.count(Upload.id)))
    total_feedback = db.scalar(select(func.count(Feedback.id)))
    avg_confidence = db.scalar(
        select(func.avg(AIPrediction.confidence_score)).where(AIPrediction.is_current.is_(True))
    )
    avg_processing_ms = db.scalar(
        select(func.avg(AIPrediction.processing_time_ms)).where(AIPrediction.is_current.is_(True))
    )
    needs_review_count = db.scalar(
        select(func.count(AIPrediction.id)).where(
            AIPrediction.is_current.is_(True), AIPrediction.needs_human_review.is_(True)
        )
    )
    return {
        "total_users": total_users or 0,
        "total_uploads": total_uploads or 0,
        "total_feedback": total_feedback or 0,
        "avg_confidence": round(float(avg_confidence), 1) if avg_confidence is not None else None,
        "avg_processing_time_ms": round(float(avg_processing_ms), 1) if avg_processing_ms is not None else None,
        "needs_review_count": needs_review_count or 0,
    }


@router.get("/dashboard")
def admin_dashboard(db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    return {"data": dashboard_service.build_admin_snapshot(db)}


@router.get("/users/{user_id}/uploads", response_model=list[UploadOut])
def list_user_uploads(
    user_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    return list(
        db.scalars(
            select(Upload)
            .where(Upload.user_id == user_id)
            .order_by(Upload.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )


@router.get("/users/{user_id}/feedback", response_model=list[FeedbackOut])
def list_user_feedback(
    user_id: uuid.UUID,
    upload_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    rows = feedback_repo.list_with_current_predictions(
        db, user_id=user_id, upload_id=upload_id, limit=limit, offset=offset
    )
    labels = upload_repo.source_label_map(db, user_id)
    out = []
    for row in rows:
        current = next((p for p in row.predictions if p.is_current), None)
        item = FeedbackOut.model_validate(row)
        item.prediction = PredictionOut.model_validate(current) if current else None
        item.source_label = labels.get(row.upload_id, "")
        out.append(item)
    return out


@router.get("/feedback/{feedback_id}", response_model=FeedbackOut)
def get_any_feedback(feedback_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    row = db.get(Feedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found")
    current = feedback_repo.current_prediction_for(db, feedback_id)
    item = FeedbackOut.model_validate(row)
    item.prediction = PredictionOut.model_validate(current) if current else None
    return item


@router.post("/feedback/{feedback_id}/confirm", response_model=PredictionOut)
def confirm_feedback_prediction_as_admin(
    feedback_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)
):
    """Admin equivalent of the "trust it" action — reviewing across every user's flagged
    items is exactly the admin cross-user view's job, so this isn't restricted to the
    feedback's own owner the way the regular /feedback/{id}/confirm endpoint is."""
    row = db.get(Feedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found")
    prediction = feedback_repo.current_prediction_for(db, feedback_id)
    if prediction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No prediction to confirm")
    return prediction_repo.mark_reviewed(db, prediction)


@router.post("/feedback/{feedback_id}/rerun", response_model=PredictionOut)
def rerun_feedback_as_admin(
    feedback_id: uuid.UUID,
    force_gpt: bool = False,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Admin equivalent of /feedback/{id}/rerun, including the "ask GPT instead" action
    (force_gpt=true bypasses the ML gate entirely — see the regular endpoint's docstring)."""
    row = db.get(Feedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found")

    text = row.cleaned_text or row.raw_text
    if force_gpt:
        result, processing_ms, raw_failed = ai_service.classify_batch([{"id": str(row.id), "text": text}])[0]
        source, ml_confidence = "GPT", None
    else:
        result, processing_ms, raw_failed, source, ml_confidence = ml_classifier_service.classify_with_gate(
            str(row.id), text
        )
    return prediction_repo.save_prediction(
        db,
        feedback_id=row.id,
        result=result,
        processing_time_ms=processing_ms,
        prompt_version=classifier_prompt.PROMPT_VERSION,
        model_name=settings.openai_model,
        raw_llm_response=raw_failed,
        prediction_source=source,
        ml_confidence=ml_confidence,
    )


@router.delete("/feedback/{feedback_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_feedback(feedback_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    row = db.get(Feedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found")
    user_id, upload_id = row.user_id, row.upload_id
    feedback_repo.delete(db, feedback_id)
    dashboard_service.refresh_snapshot(db, user_id=user_id, upload_id=upload_id)
    dashboard_service.refresh_snapshot(db, user_id=user_id, upload_id=None)


@router.delete("/uploads/{upload_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_upload(upload_id: uuid.UUID, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    upload = db.get(Upload, upload_id)
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    user_id = upload.user_id
    upload_repo.delete(db, upload_id)
    dashboard_service.refresh_snapshot(db, user_id=user_id, upload_id=None)
