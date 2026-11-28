"""Admin authentication: bcrypt password hashes + short-lived JWT bearer tokens."""

from __future__ import annotations

import datetime as dt
import secrets
import time
from collections import defaultdict, deque
from functools import wraps

import bcrypt
import jwt
from flask import Blueprint, jsonify, request

from backend import storage
from backend.config import Config

auth_bp = Blueprint("auth", __name__)
TOKEN_HOURS = 8


def ensure_admin_account() -> None:
    """Create the first admin from ADMIN_USERNAME / ADMIN_PASSWORD if none exists."""
    if storage.count_admins():
        return
    password = Config.ADMIN_PASSWORD
    generated = not password
    if generated:
        password = secrets.token_urlsafe(12)
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    storage.create_admin(Config.ADMIN_USERNAME, hashed)
    if generated:
        print(f"[parkvision] Created admin '{Config.ADMIN_USERNAME}' with generated password: {password}")
        print("[parkvision] Set ADMIN_PASSWORD to choose your own.")


def _decode(token: str):
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return jwt.decode(token, Config.SECRET_KEY, algorithms=["HS256"])


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        token = request.headers.get("Authorization", "") or request.args.get("token", "")
        if not token:
            return jsonify({"error": "Sign in as an admin to use this."}), 401
        try:
            request.admin = _decode(token)
        except jwt.PyJWTError:
            return jsonify({"error": "Your admin session has expired. Sign in again."}), 401
        return f(*args, **kwargs)
    return wrapper


# Simple per-IP rate limiter (in memory, good enough for a single-process demo).
_hits: dict = defaultdict(deque)


def rate_limited(key: str, limit: int, per_seconds: int):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            ip = (request.headers.get("X-Forwarded-For", request.remote_addr or "?")
                  .split(",")[0].strip())
            q = _hits[(key, ip)]
            now = time.time()
            while q and now - q[0] > per_seconds:
                q.popleft()
            if len(q) >= limit:
                return jsonify({"error": "Too many requests from your connection. Try again in a few minutes."}), 429
            q.append(now)
            return f(*args, **kwargs)
        return wrapper
    return decorator


@auth_bp.route("/login", methods=["POST"])
@rate_limited("login", limit=10, per_seconds=300)
def login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not username or not password:
        return jsonify({"error": "Enter your username and password."}), 400
    admin = storage.get_admin_by_username(username)
    if not admin or not bcrypt.checkpw(password.encode(), admin["password_hash"].encode()):
        return jsonify({"error": "That username and password don't match."}), 401
    token = jwt.encode(
        {"sub": str(admin["id"]), "username": admin["username"],
         "exp": dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=TOKEN_HOURS)},
        Config.SECRET_KEY, algorithm="HS256",
    )
    return jsonify({"token": token, "username": admin["username"], "expires_in_hours": TOKEN_HOURS})
