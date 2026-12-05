# Build from the repository root (needs ./common):  docker compose build notification
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 2_process_centric/notification/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 2_process_centric/notification/app.py ./
RUN useradd --system --no-create-home notification
USER notification

EXPOSE 5900
CMD ["python", "app.py"]
