FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    nodejs \
    && rm -rf /var/lib/apt/lists/*

# Non-root user with UID 1000 (compatible with Render, Cloud Run, and Hugging Face Spaces)
RUN useradd -m -u 1000 appuser

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir -U yt-dlp

COPY --chown=appuser:appuser app.py .
COPY --chown=appuser:appuser static ./static

USER appuser

EXPOSE 7860

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-7860} --workers 1 --threads 4 --timeout 300 app:app"]
