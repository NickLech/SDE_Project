# Build from the repository root (needs ./common):  docker compose build telegram_adapter
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 5_adapters/telegram_adapter/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 5_adapters/telegram_adapter/app.py ./
RUN useradd --system --no-create-home adapter
USER adapter

EXPOSE 5520
CMD ["python", "app.py"]
