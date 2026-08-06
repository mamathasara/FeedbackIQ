"""
Orchestrates the 8-stage ingestion pipeline for paste/CSV uploads:
Reading File -> Cleaning Data -> Removing Duplicates -> Running AI ->
Extracting Themes -> Generating Summary -> Saving Database -> Dashboard Ready.

Runs as a FastAPI BackgroundTasks job (see api/v1/endpoints/uploads.py) with
its own DB session — background tasks outlive the request that scheduled
them, so they cannot reuse the request-scoped session.

"Reading File" happens synchronously in the endpoint before this is
scheduled (fast: just parsing + row inserts) so the client gets an
upload_id immediately; this module picks up from "Cleaning Data" onward.

"Removing Duplicates" here is the cheap, non-LLM exact-match pass (collapse
literal repeats before spending AI classification cost on them) — the
semantic, theme-aware fuzzy+LLM dedup runs later, folded into "Extracting
Themes" since it genuinely needs the themes classification just produced.

Exact duplicates are classified once: only the first occurrence of each
distinct cleaned_text is sent to the LLM. Every other occurrence gets its
own AIPrediction row copied from that representative's result (no extra
OpenAI calls) so it still counts in dashboard metrics and listings, while
`is_duplicate_of` still records the relationship.
"""

import logging
import time
import uuid
from collections import defaultdict

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.feedback import Feedback
from app.db.session import SessionLocal
from app.prompts import classifier_prompt
from app.repositories import feedback_repo, prediction_repo, upload_repo
from app.services import (
    ai_service,
    contradiction_service,
    dashboard_service,
    duplicate_service,
    ingestion_service,
    ml_classifier_service,
)

logger = logging.getLogger(__name__)
settings = get_settings()


def run(upload_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        _run(db, upload_id)
    except Exception as exc:
        logger.exception("Pipeline failed for upload %s", upload_id)
        db.rollback()
        from app.db.models.upload import Upload

        upload = db.get(Upload, upload_id)
        if upload is not None:
            _fail_upload(db, upload, upload.current_stage or "unknown", str(exc))
    finally:
        db.close()


def _fail_upload(db: Session, upload, stage: str, detail: str) -> None:
    upload_repo.set_stage(db, upload, stage=stage, status="failed", detail=detail)


def _run(db: Session, upload_id: uuid.UUID) -> None:
    from app.db.models.upload import Upload

    upload = db.get(Upload, upload_id)
    if upload is None:
        logger.error("Pipeline invoked for missing upload %s", upload_id)
        return

    upload_repo.mark_processing(db, upload)

    # --- Cleaning Data ---
    upload_repo.set_stage(db, upload, stage="cleaning_data", status="started")
    all_rows = feedback_repo.list_for_upload(db, upload_id)
    clean_rows: list[Feedback] = []
    dropped = 0
    for row in all_rows:
        cleaned = ingestion_service.clean_text(row.raw_text)
        if cleaned is None:
            dropped += 1
            continue
        db.query(Feedback).filter(Feedback.id == row.id).update({"cleaned_text": cleaned})
        row.cleaned_text = cleaned
        clean_rows.append(row)
    db.commit()
    upload_repo.increment_processed(db, upload, failed=dropped)
    upload_repo.set_stage(db, upload, stage="cleaning_data", status="completed", detail=f"dropped={dropped}")

    if not clean_rows:
        _fail_upload(db, upload, "cleaning_data", "No usable feedback text after cleaning.")
        return

    # --- Removing Duplicates (cheap exact-match pass) ---
    upload_repo.set_stage(db, upload, stage="removing_duplicates", status="started")
    seen_text: dict[str, uuid.UUID] = {}
    unique_rows: list[Feedback] = []
    exact_duplicates_by_representative: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for row in clean_rows:
        key = row.cleaned_text.lower().strip()
        if key in seen_text:
            representative_id = seen_text[key]
            db.query(Feedback).filter(Feedback.id == row.id).update(
                {"is_duplicate_of": representative_id}
            )
            exact_duplicates_by_representative[representative_id].append(row.id)
        else:
            seen_text[key] = row.id
            unique_rows.append(row)
    db.commit()
    upload_repo.set_stage(
        db, upload, stage="removing_duplicates", status="completed",
        detail=f"exact_duplicates_removed={len(clean_rows) - len(unique_rows)}",
    )

    # --- Running AI ---
    # Hybrid ML + LLM (knowledge distillation): each row is first scored by the
    # local ML classifier (ml_classifier_service). If its confidence clears
    # ml_confidence_threshold, GPT is skipped for that row entirely; otherwise
    # it falls into the same batched ai_service.classify_batch() call as before.
    # See README: "Hybrid ML + LLM Classification".
    upload_repo.set_stage(db, upload, stage="running_ai", status="started")
    themes_by_id: dict[uuid.UUID, str] = {}
    sentiments_by_id: dict[uuid.UUID, str] = {}
    processed = 0
    duplicates_backfilled = 0
    ml_handled_count = 0
    gpt_handled_count = 0
    for batch_start in range(0, len(unique_rows), classifier_prompt.BATCH_SIZE):
        batch = unique_rows[batch_start : batch_start + classifier_prompt.BATCH_SIZE]

        ml_outcomes: dict[uuid.UUID, tuple] = {}  # feedback_id -> (ClassificationResult, ms, confidence)
        gpt_rows: list[Feedback] = []
        for row in batch:
            ml_started = time.perf_counter()
            ml_result = ml_classifier_service.classify(row.cleaned_text)
            ml_ms = max(int((time.perf_counter() - ml_started) * 1000), 1)

            if ml_result is not None and ml_result["confidence"] >= settings.ml_confidence_threshold:
                classification = ml_classifier_service.to_classification_result(
                    item_id=str(row.id), text=row.cleaned_text,
                    category=ml_result["prediction"], confidence=ml_result["confidence"],
                )
                ml_outcomes[row.id] = (classification, ml_ms, ml_result["confidence"])
            else:
                logger.debug(
                    "Upload %s: item %s falling back to GPT (ml_confidence=%s, threshold=%.2f)",
                    upload_id, row.id,
                    f"{ml_result['confidence']:.3f}" if ml_result else "no-model",
                    settings.ml_confidence_threshold,
                )
                gpt_rows.append(row)

        gpt_results: dict[uuid.UUID, tuple] = {}
        if gpt_rows:
            call_items = [{"id": str(row.id), "text": row.cleaned_text} for row in gpt_rows]
            results = ai_service.classify_batch(call_items)
            gpt_results = {row.id: result_tuple for row, result_tuple in zip(gpt_rows, results)}

        batch_backfilled = 0
        for row in batch:
            if row.id in ml_outcomes:
                classification, processing_ms, ml_confidence = ml_outcomes[row.id]
                prediction = prediction_repo.save_prediction(
                    db,
                    feedback_id=row.id,
                    result=classification,
                    processing_time_ms=processing_ms,
                    prompt_version=classifier_prompt.PROMPT_VERSION,
                    model_name=settings.openai_model,
                    prediction_source="ML",
                    ml_confidence=ml_confidence,
                )
                ml_handled_count += 1
            else:
                result, processing_ms, raw_failed = gpt_results[row.id]
                prediction = prediction_repo.save_prediction(
                    db,
                    feedback_id=row.id,
                    result=result,
                    processing_time_ms=processing_ms,
                    prompt_version=classifier_prompt.PROMPT_VERSION,
                    model_name=settings.openai_model,
                    raw_llm_response=raw_failed,
                    prediction_source="GPT",
                )
                gpt_handled_count += 1

            themes_by_id[row.id] = prediction.theme
            sentiments_by_id[row.id] = prediction.sentiment
            processed += 1

            for duplicate_id in exact_duplicates_by_representative.get(row.id, []):
                prediction_repo.copy_prediction(db, source=prediction, feedback_id=duplicate_id)
                batch_backfilled += 1

        duplicates_backfilled += batch_backfilled
        upload_repo.increment_processed(db, upload, processed=len(batch) + batch_backfilled)

    logger.info(
        "Upload %s: %d item(s) handled by ML, %d by GPT (threshold=%.2f)",
        upload_id, ml_handled_count, gpt_handled_count, settings.ml_confidence_threshold,
    )
    upload_repo.set_stage(
        db, upload, stage="running_ai", status="completed",
        detail=(
            f"classified={processed}, exact_duplicates_backfilled={duplicates_backfilled}, "
            f"ml_handled={ml_handled_count}, gpt_handled={gpt_handled_count}"
        ),
    )

    # --- Extracting Themes (theme-aware semantic dedup + contradiction detection) ---
    upload_repo.set_stage(db, upload, stage="extracting_themes", status="started")
    try:
        groups_created = duplicate_service.run_duplicate_detection(
            db, upload_id=upload_id, feedback_rows=unique_rows, themes_by_feedback_id=themes_by_id
        )
        contradictions_created = contradiction_service.run_contradiction_detection(
            db,
            upload_id=upload_id,
            feedback_rows=unique_rows,
            themes_by_feedback_id=themes_by_id,
            sentiments_by_feedback_id=sentiments_by_id,
        )
        detail = f"duplicate_groups={groups_created}, contradictions={contradictions_created}"
    except Exception as exc:  # dedup/contradiction failures should not abort the whole upload
        logger.exception("Duplicate/contradiction detection failed for upload %s", upload_id)
        detail = f"failed: {exc}"
    upload_repo.set_stage(db, upload, stage="extracting_themes", status="completed", detail=detail)

    # --- Generating Summary + Saving Database + Dashboard Ready ---
    upload_repo.set_stage(db, upload, stage="generating_summary", status="started")
    dashboard_service.refresh_snapshot(db, user_id=upload.user_id, upload_id=upload_id)
    upload_repo.set_stage(db, upload, stage="generating_summary", status="completed")

    upload_repo.set_stage(db, upload, stage="saving_database", status="started")
    upload_repo.set_stage(db, upload, stage="saving_database", status="completed")

    dashboard_service.refresh_snapshot(db, user_id=upload.user_id, upload_id=None)  # all-time snapshot too
    upload_repo.mark_completed(db, upload)
    upload_repo.set_stage(db, upload, stage="dashboard_ready", status="completed")
