# Build from the repository root (needs ./common):  docker compose build irrigation_control
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 2_process_centric/irrigation_control/requirements.txt .
RUN pip install -r requirements.txt

COPY common/ ./common/
COPY 2_process_centric/irrigation_control/app.py ./
COPY 2_process_centric/irrigation_control/components/ ./components/
RUN useradd --system --no-create-home control
USER control

EXPOSE 5600
CMD ["python", "app.py"]
