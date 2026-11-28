"""Shared Flask extensions (kept separate to avoid circular imports)."""

from flask_socketio import SocketIO

# Threading mode works with gunicorn's threaded worker and needs no extra event loop.
socketio = SocketIO(async_mode="threading", cors_allowed_origins=[])
