FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    LEXICON_HOST=0.0.0.0 \
    LEXICON_PORT=8765

WORKDIR /app

COPY engine/ ./engine/
COPY scripts/ ./scripts/
COPY web/ ./web/
COPY vendor/ ./vendor/
COPY server.py config.example.json README.md ./

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/status', timeout=3)"

CMD ["python3", "server.py"]
