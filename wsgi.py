"""Production entry point:  gunicorn -w 1 --threads 32 -b 0.0.0.0:$PORT wsgi:app

Use exactly one worker: bookings and camera state are kept in one process.
"""

from backend.app import create_app

app = create_app()
