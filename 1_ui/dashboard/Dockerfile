# Build from the repository root (needs ./common):  docker compose build dashboard
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

# A headless Chromium and fonts (Inter, as the dashboard) for Kaleido, which renders the Plotly charts the MCP tools
# return as PNG (about 550 MB; the full chromium package would add about 1 GB)
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium-headless-shell fonts-inter fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
ENV BROWSER_PATH=/usr/bin/chromium-headless-shell

WORKDIR /app
COPY 1_ui/dashboard/requirements.txt .
RUN pip install -r requirements.txt

COPY common/__init__.py common/tokens.py common/localtime.py ./common/
COPY 1_ui/dashboard/app.py 1_ui/dashboard/core.py 1_ui/dashboard/viewmodel.py 1_ui/dashboard/gui_callbacks.py \
     1_ui/dashboard/mcp_tools.py 1_ui/dashboard/charts.py ./
COPY 1_ui/dashboard/components/ ./components/
COPY 1_ui/dashboard/assets/ ./assets/
RUN useradd --system --no-create-home dash
USER dash

EXPOSE 8050
CMD ["python", "app.py"]
