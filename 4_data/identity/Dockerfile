# Build from the repository root (needs ./common):  docker compose build identity
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 4_data/identity/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 4_data/identity/app.py 4_data/identity/schema.sql ./
COPY 4_data/identity/components/ ./components/
RUN useradd --system --no-create-home identity && mkdir /data && chown identity /data
USER identity

EXPOSE 5200
CMD ["python", "app.py"]
