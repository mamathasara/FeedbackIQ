"""
Local ML classifier: the "student" side of the knowledge-distillation pipeline
described in the README (Hybrid ML + LLM Classification). GPT is the teacher —
every prediction it has ever made is a labelled training example — and
train_model.py periodically fits a TF-IDF + Logistic Regression model on that
history. This module just loads that trained model and scores new text.

pipeline_service calls classify() first; when it returns a confidence at or
above settings.ml_confidence_threshold, GPT is skipped entirely for that item.
Below threshold (or if no model has been trained yet), the caller falls back
to ai_service.classify_batch() exactly as before.
"""

import logging
import time
from pathlib import Path

import joblib

from app.core.config import get_settings
from app.prompts._shared.schemas import ClassificationResult
from app.services import ai_service, heuristic_classifier

logger = logging.getLogger(__name__)
settings = get_settings()

_model = None
_model_mtime: float | None = None


def _load_model():
    """
    Loads the joblib model, re-loading if the file on disk has changed since
    the last load. A retrain (train_model.py) overwrites the same path while
    the server keeps running — caching "no model" or a stale model forever
    after the first call would mean retraining silently never takes effect
    without a manual restart, so freshness is checked via mtime on every call
    rather than a load-once flag. stat() is a cheap syscall next to the
    TF-IDF + predict_proba work classify() already does per call.
    """
    global _model, _model_mtime
    model_path = Path(settings.ml_model_path)

    if not model_path.exists():
        if _model is not None:
            logger.warning("ML model file %s no longer exists — falling back to GPT.", model_path)
        _model, _model_mtime = None, None
        return None

    current_mtime = model_path.stat().st_mtime
    if _model is None or current_mtime != _model_mtime:
        _model = joblib.load(model_path)
        _model_mtime = current_mtime
        logger.info("ML category model (re)loaded from %s (mtime=%s)", model_path, current_mtime)

    return _model


def classify(text: str) -> dict | None:
    """
    Predicts category for a single piece of cleaned feedback text.

    Returns {"prediction": category, "confidence": float in [0, 1]}, or None
    if no trained model is available — callers must treat None the same as
    "below threshold" and fall back to GPT.
    """
    model = _load_model()
    if model is None:
        return None

    probabilities = model.predict_proba([text])[0]
    best_index = probabilities.argmax()
    prediction = str(model.classes_[best_index])
    confidence = float(probabilities[best_index])
    logger.debug("ML classifier: %r -> %s (confidence=%.3f)", text[:60], prediction, confidence)
    return {"prediction": prediction, "confidence": confidence}


def to_classification_result(*, item_id: str, text: str, category: str, confidence: float) -> ClassificationResult:
    """
    Wraps an ML category prediction in the same ClassificationResult shape GPT
    returns, so pipeline_service can save it through the existing
    prediction_repo.save_prediction() call unchanged.

    The model is category-only today (see README limitations) — sentiment/
    emotion/urgency/severity/business_impact/intent/theme are filled in by
    heuristic_classifier's keyword matching, not a second trained model (a
    from-scratch experiment on real GPT-labelled sentiment data barely beat
    guessing the majority class, well short of category's accuracy — see
    README). These stay unverified estimates, not GPT-equivalent judgments:
    dashboard_service.py still excludes them from aggregates for ML-sourced
    rows, and the frontend marks them as estimates rather than confirmed.

    Confidence between ml_confidence_threshold and ml_high_confidence_threshold
    still skips GPT (keeps the cost saving) but sets needs_human_review=True —
    calibration on held-out data showed accuracy doesn't cleanly improve across
    that band at current data volume, so it's surfaced for review rather than
    presented with the same unqualified trust as a high-confidence answer.
    """
    settings = get_settings()
    needs_review = confidence < settings.ml_high_confidence_threshold
    estimated = heuristic_classifier.estimate_fields(text, category)

    explanation = (
        "Category classified by the local ML model (TF-IDF + Logistic Regression); GPT "
        "was skipped because confidence met the configured threshold. Sentiment/emotion/"
        "urgency/severity/business_impact/theme are keyword-based estimates, not GPT judgments."
    )
    suggested_action = "No GPT-generated action for this item — ML handled category only."
    if needs_review:
        explanation += " Below the high-confidence bar — flagged for review."
        suggested_action += " Please verify the category manually."

    return ClassificationResult(
        id=item_id,
        category=category,
        sentiment=estimated["sentiment"],
        emotion=estimated["emotion"],
        urgency=estimated["urgency"],
        severity=estimated["severity"],
        business_impact=estimated["business_impact"],
        intent=estimated["intent"],
        theme=estimated["theme"],
        confidence=round(confidence * 100),
        explanation=explanation,
        suggested_action=suggested_action,
        needs_human_review=needs_review,
    )


def classify_with_gate(item_id: str, text: str) -> tuple[ClassificationResult, int, str | None, str, float | None]:
    """
    Single-item version of the hybrid gate pipeline_service applies per-batch —
    for callers that only ever handle one item at a time (feedback.py's single
    and rerun endpoints), so they get the same ML-first-then-GPT behavior as
    bulk uploads instead of always calling GPT.

    Returns (result, processing_time_ms, raw_llm_response_on_failure,
    prediction_source, ml_confidence) — matching prediction_repo.save_prediction's
    parameters directly so callers don't re-implement the threshold check.
    """
    settings = get_settings()
    started = time.perf_counter()
    ml_result = classify(text)
    ml_ms = max(int((time.perf_counter() - started) * 1000), 1)

    if ml_result is not None and ml_result["confidence"] >= settings.ml_confidence_threshold:
        classification = to_classification_result(
            item_id=item_id, text=text, category=ml_result["prediction"], confidence=ml_result["confidence"]
        )
        return classification, ml_ms, None, "ML", ml_result["confidence"]

    result, processing_ms, raw_failed = ai_service.classify_batch([{"id": item_id, "text": text}])[0]
    return result, processing_ms, raw_failed, "GPT", None
