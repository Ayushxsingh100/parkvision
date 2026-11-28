# Demo-mode image: ~250 MB, no OpenCV or PyTorch.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PARKVISION_MODE=demo PORT=8000
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend backend
COPY detection detection
COPY soft_computing soft_computing
COPY config config
COPY demo_data demo_data
COPY silicon/results silicon/results
COPY static static
COPY templates templates
COPY cameras.json wsgi.py run.py ./

RUN useradd --create-home app && mkdir -p tmp && chown -R app:app /app
USER app

EXPOSE 8000
# One worker on purpose: bookings and camera state live in a single process.
CMD gunicorn -w 1 --threads 32 -b 0.0.0.0:${PORT} --timeout 60 wsgi:app
