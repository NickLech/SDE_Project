# Build from the repository root (needs ./common):  docker compose build dashboard
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY 1_ui/dashboard/requirements.txt .
RUN pip install -r requirements.txt

COPY common/__init__.py common/tokens.py ./common/
COPY 1_ui/dashboard/app.py 1_ui/dashboard/auth.py 1_ui/dashboard/core.py 1_ui/dashboard/viewmodel.py 1_ui/dashboard/callbacks.py ./
COPY 1_ui/dashboard/components/ ./components/
COPY 1_ui/dashboard/assets/ ./assets/
RUN useradd --system --no-create-home dash
USER dash

EXPOSE 8050
CMD ["python", "app.py"]
