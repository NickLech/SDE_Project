# Build from the repository root (needs ./common):  docker compose build history
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 4_data/history/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 4_data/history/app.py 4_data/history/schema.sql ./
RUN useradd --system --no-create-home history && mkdir /data && chown history /data
USER history

EXPOSE 5700
CMD ["python", "app.py"]
