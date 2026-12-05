# Build from the repository root (needs ./common):  docker compose build alert_rules
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 3_business_logic/alert_rules/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 3_business_logic/alert_rules/app.py ./
RUN useradd --system --no-create-home rules
USER rules

EXPOSE 5410
CMD ["python", "app.py"]
