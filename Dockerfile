FROM python:3.13-slim

ARG UID=1000
ARG GID=1000

ENV PATH="/opt/venv/bin:${PATH}" \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TWITCH_RECORDER_HOST=0.0.0.0 \
    TWITCH_RECORDER_PORT=8765 \
    TWITCH_RECORDER_DATA_DIR=/app/data

WORKDIR /app

RUN python -m venv /opt/venv

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY twitch_recorder ./twitch_recorder

RUN set -eux; \
    groupadd --gid "${GID}" app; \
    useradd --uid "${UID}" --gid "${GID}" --create-home app; \
    mkdir -p /app/data /app/recordings; \
    chown -R app:app /app /opt/venv

USER app

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/status' % os.environ.get('TWITCH_RECORDER_PORT', '8765'), timeout=3).read()"

CMD ["python", "-m", "twitch_recorder"]

