# Build from the repository root (needs ./common):  docker compose build schedule
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 4_data/schedule/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 4_data/schedule/app.py 4_data/schedule/schema.sql ./
COPY 4_data/schedule/components/ ./components/
RUN useradd --system --no-create-home schedule && mkdir /data && chown schedule /data
USER schedule

EXPOSE 5300
CMD ["python", "app.py"]
