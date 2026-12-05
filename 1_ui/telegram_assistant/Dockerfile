# Build from the repository root (needs ./common):  docker compose build telegram_assistant
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 1_ui/telegram_assistant/requirements.txt .
RUN pip install -r requirements.txt

COPY common/__init__.py common/tokens.py common/localtime.py ./common/
COPY 1_ui/telegram_assistant/*.py ./
RUN useradd --system --no-create-home assistant
USER assistant

CMD ["python", "app.py"]
