FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY field/zone/requirements.txt .
RUN pip install -r requirements.txt

COPY field/soil/app.py ./soil/app.py
COPY field/temperature/app.py ./temperature/app.py
COPY field/humidity/app.py ./humidity/app.py
COPY field/sprinkler/app.py ./sprinkler/app.py
COPY field/zone/supervisord.conf /etc/supervisord.conf

RUN useradd --system --no-create-home sensor \
    && useradd --system --no-create-home actuator \
    && printf '#!/bin/sh\nexec supervisorctl -c /etc/supervisord.conf "$@"\n' > /usr/local/bin/zonectl \
    && chmod +x /usr/local/bin/zonectl

EXPOSE 5001 5002
CMD ["supervisord", "-c", "/etc/supervisord.conf"]
