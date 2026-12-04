# Build from the repository root (needs ./common):  docker compose build scheduler
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 3_business_logic/scheduler/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 3_business_logic/scheduler/app.py ./
COPY 3_business_logic/scheduler/components/ ./components/
RUN useradd --system --no-create-home scheduler
USER scheduler

EXPOSE 5400
CMD ["python", "app.py"]
