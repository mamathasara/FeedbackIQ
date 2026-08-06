from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ — used to anchor ml_model_path so it resolves the same way regardless
# of the process's current working directory (uvicorn vs. train_model.py).
BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str
    openai_api_key: str
    openai_model: str = "gpt-4o-mini"

    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440

    frontend_origin: str = "http://localhost:5173"
    env: str = "development"

    # Hybrid ML + LLM classification (see README: Hybrid ML + LLM Classification).
    # ml_confidence_threshold gates whether ML answers at all (below it, GPT is called).
    # ml_high_confidence_threshold gates whether an ML answer is trusted outright vs
    # flagged needs_human_review=True — calibration showed accuracy is flat/noisy
    # between these two bars at current data volume, not a clean confidence curve,
    # so ML answers in that band are kept (still saves the GPT call) but marked for
    # review rather than presented with unqualified confidence.
    ml_confidence_threshold: float = 0.5
    ml_high_confidence_threshold: float = 0.8
    ml_model_path: str = str(BASE_DIR / "models" / "category_classifier.joblib")


@lru_cache
def get_settings() -> Settings:
    return Settings()

#keeps secret keys out of code and loads settings once(@lru_cache) and creates object for future use.
