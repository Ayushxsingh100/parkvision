"""Start ParkVision locally:  python run.py

Demo mode (default) needs only requirements.txt.
Live mode:  PARKVISION_MODE=live python run.py   (needs requirements-live.txt)
"""

from backend.app import create_app
from backend.config import Config
from backend.extensions import socketio

app = create_app()

if __name__ == "__main__":
    print(f"ParkVision ({Config.MODE} mode) on http://localhost:{Config.PORT}")
    socketio.run(app, host=Config.HOST, port=Config.PORT, debug=Config.DEBUG,
                 use_reloader=False, allow_unsafe_werkzeug=True)
