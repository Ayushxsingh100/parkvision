"""Application configuration.

Every setting can be overridden with an environment variable, so secrets never
have to live in the repository. See `.env.example` for the full list.
"""

import os
import secrets

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    # "demo" replays pre-computed computer-vision results (light, free to host).
    # "live" runs YOLOv8 + DeepSORT + EasyOCR on the video sources in real time.
    MODE = os.getenv("PARKVISION_MODE", "demo").strip().lower()

    # A random key is generated per process if none is configured. That is safe,
    # but admin sessions will not survive a restart, so set SECRET_KEY in production.
    SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)

    # The first admin account is created from these values on startup.
    # If ADMIN_PASSWORD is not set, a random one is generated and printed once.
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

    DEBUG = _env_bool("FLASK_DEBUG", False)
    HOST = os.getenv("HOST", "0.0.0.0")
    PORT = int(os.getenv("PORT", "5000"))

    # All user-facing times are shown in this zone (the demo lot is in India).
    TIMEZONE = os.getenv("APP_TIMEZONE", "Asia/Kolkata")

    # Runtime data (bookings, receipts, logs). Ephemeral on most free hosts.
    DATA_DIR = os.getenv("DATA_DIR", os.path.join(ROOT_DIR, "tmp", "data"))
    RECEIPTS_DIR = os.getenv("RECEIPTS_DIR", os.path.join(ROOT_DIR, "tmp", "receipts"))
    MAX_LOG_LINES = int(os.getenv("MAX_LOG_LINES", "2000"))

    # Computer vision (live mode only)
    VEHICLE_MODEL_PATH = os.path.join(ROOT_DIR, "models", "yolov8n.pt")
    _PLATE_MODEL = os.path.join(ROOT_DIR, "models", "best_plate.pt")
    PLATE_MODEL_PATH = _PLATE_MODEL if os.path.exists(_PLATE_MODEL) else None
    CAMERAS_JSON = os.path.join(ROOT_DIR, "cameras.json")

    # Demo mode assets produced by tools/precompute_demo.py
    DEMO_TIMELINE = os.path.join(ROOT_DIR, "demo_data", "timeline.json")
    DEMO_VIDEO_DIR = os.path.join(ROOT_DIR, "static", "demo")

    # Rules
    SPEED_LIMIT_KMPH = float(os.getenv("SPEED_LIMIT_KMPH", "10"))
    OVERSTAY_MINUTES = float(os.getenv("OVERSTAY_MINUTES", "240"))

    # Soft computing
    OPTIMIZED_CONFIG_PATH = os.path.join(ROOT_DIR, "backend", "config_optimized.json")
