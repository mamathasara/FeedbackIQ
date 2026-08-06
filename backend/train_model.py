"""
Trains the local "student" category classifier from the application's own
GPT-labelled history — knowledge distillation, where every past GPT
classification is a training label for a much cheaper TF-IDF + Logistic
Regression model. See README: "Hybrid ML + LLM Classification".

Only rows GPT itself classified (prediction_source="GPT") are used as
training labels. ML-sourced predictions are excluded on purpose: training the
student on its own past predictions instead of the teacher's would let early
mistakes compound across retraining cycles rather than staying anchored to
GPT's judgment.

Usage (from backend/, with the venv active and DATABASE_URL set):
    python train_model.py
"""

import logging
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import joblib  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import classification_report, confusion_matrix  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.logging import configure_logging  # noqa: E402
from app.db.models.feedback import Feedback  # noqa: E402
from app.db.models.prediction import AIPrediction  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402

configure_logging()
logger = logging.getLogger("train_model")
settings = get_settings()

MIN_SAMPLES_TO_TRAIN = 10
MIN_SAMPLES_FOR_STRATIFY = 20  # below this, a stratified split risks leaving a class empty


def load_training_data() -> tuple[list[str], list[str]]:
    """
    Reads (cleaned_text, category) pairs for every current, GPT-labelled
    prediction, deduped by exact text (keeping the earliest occurrence).

    Repeated feedback (e.g. the same short phrase submitted several times
    while testing) would otherwise let identical rows land on both sides of
    train_test_split — the model would "recognize" a validation row it
    memorized verbatim during training, silently inflating both the reported
    validation accuracy and the confidence-gate coverage number without the
    model having learned anything new. Measured directly: 245 raw rows here
    were only 177 distinct texts — 28% duplication.
    """
    db = SessionLocal()
    try:
        rows = (
            db.query(Feedback.cleaned_text, AIPrediction.category)
            .join(AIPrediction, AIPrediction.feedback_id == Feedback.id)
            .filter(
                AIPrediction.is_current.is_(True),
                AIPrediction.prediction_source == "GPT",
                Feedback.cleaned_text.isnot(None),
            )
            .order_by(Feedback.created_at)
            .all()
        )
    finally:
        db.close()

    seen: set[str] = set()
    texts: list[str] = []
    labels: list[str] = []
    for cleaned_text, category in rows:
        key = cleaned_text.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        texts.append(cleaned_text)
        labels.append(category)
    return texts, labels


def build_pipeline() -> Pipeline:
    return Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(max_features=5000, ngram_range=(1, 2), min_df=2, stop_words="english"),
            ),
            # class_weight="balanced" matters here: category labels (Bug, Praise, Question, ...)
            # are rarely evenly distributed in real feedback, and an unweighted model would just
            # learn to always predict the majority class.
            # C=5.0 (default is 1.0): measured directly on a deduped, leakage-free held-out
            # split — default regularization cleared the 0.5 confidence gate on ZERO validation
            # items; C=5.0 clears it on 50% of them at 83% accuracy on that subset. C=10 covers
            # more (61%) but is less trustworthy when it fires (73%) — 5.0 was the better
            # precision/coverage tradeoff of the two, not just "less regularization is free."
            ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", C=5.0)),
        ]
    )


def train() -> None:
    texts, labels = load_training_data()
    n_samples = len(texts)
    logger.info("Loaded %d GPT-labelled training sample(s)", n_samples)
    print(f"Number of samples: {n_samples}")

    if n_samples < MIN_SAMPLES_TO_TRAIN:
        raise SystemExit(
            f"Only {n_samples} GPT-labelled sample(s) available — need at least "
            f"{MIN_SAMPLES_TO_TRAIN}. Upload and classify more feedback first."
        )

    label_counts = Counter(labels)
    can_stratify = n_samples >= MIN_SAMPLES_FOR_STRATIFY and min(label_counts.values()) >= 2
    split_kwargs = {"test_size": 0.2, "random_state": 42}
    if can_stratify:
        split_kwargs["stratify"] = labels
    else:
        logger.warning("Dataset too small/imbalanced to stratify — using a plain random split.")

    X_train, X_val, y_train, y_val = train_test_split(texts, labels, **split_kwargs)

    pipeline = build_pipeline()
    pipeline.fit(X_train, y_train)

    train_accuracy = pipeline.score(X_train, y_train)
    val_accuracy = pipeline.score(X_val, y_val)
    val_predictions = pipeline.predict(X_val)
    labels_sorted = sorted(label_counts.keys())

    print(f"Train accuracy: {train_accuracy:.3f}")
    print(f"Validation accuracy: {val_accuracy:.3f}")
    print("\nConfusion matrix (rows=actual, cols=predicted):")
    print(labels_sorted)
    print(confusion_matrix(y_val, val_predictions, labels=labels_sorted))
    print("\nClassification report:")
    print(classification_report(y_val, val_predictions, labels=labels_sorted, zero_division=0))

    model_path = Path(settings.ml_model_path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, model_path)

    logger.info("Training completed — model saved to %s", model_path)
    print(f"\nModel saved to {model_path}")


if __name__ == "__main__":
    train()
