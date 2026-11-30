FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend

WORKDIR /app

RUN groupadd --system jobpilot && useradd --system --gid jobpilot --create-home jobpilot

COPY backend/requirements-web.txt /app/backend/requirements-web.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/backend/requirements-web.txt

COPY --chown=jobpilot:jobpilot backend /app/backend
COPY --chown=jobpilot:jobpilot web /app/web

USER jobpilot
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT','8000') + '/api/health', timeout=3)" || exit 1

CMD ["sh", "-c", "uvicorn jobpilot.webapp:app --host 0.0.0.0 --port ${PORT:-8000}"]
