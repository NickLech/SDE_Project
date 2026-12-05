# Build from the repository root (needs ./common):  docker compose build field_insight
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 2_process_centric/field_insight/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 2_process_centric/field_insight/app.py ./
RUN useradd --system --no-create-home insight
USER insight

EXPOSE 5800
CMD ["python", "app.py"]
