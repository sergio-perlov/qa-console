# QA Console in a container: docker compose up, then open http://localhost:5000
FROM python:3.12-slim

# git: the runner reads diffs and branches of the repository under test
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 qa \
    && mkdir /data && chown qa:qa /data

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY qa_console ./qa_console
RUN pip install --no-cache-dir .

USER qa
ENV QA_CONSOLE_DATA=/data \
    QA_CONSOLE_HOST=0.0.0.0 \
    QA_CONSOLE_PORT=5000 \
    PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/settings')"
ENTRYPOINT ["qa-console"]
