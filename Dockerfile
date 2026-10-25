FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production

WORKDIR /app


# Install the rest of the requirements
COPY requirements.txt .
RUN pip install --default-timeout=100 --retries 5 --no-cache-dir --verbose -r requirements.txt

# Copy the rest of the application code
COPY . .

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app

USER appuser
EXPOSE 8080

CMD ["sh", "-c", "export WEB_CONCURRENCY=\"${WEB_CONCURRENCY:-2}\"; exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers \"$WEB_CONCURRENCY\" --threads ${GUNICORN_THREADS:-4} --worker-class gthread --timeout ${GUNICORN_TIMEOUT:-90} --max-requests 1000 --max-requests-jitter 100 app:app"]
