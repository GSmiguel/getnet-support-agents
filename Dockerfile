FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
WORKDIR /srv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1 EMBEDDING_CACHE_DIR=/srv/models

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

# Bake the embedding model into the image so containers start offline.
ARG EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBEDDING_MODEL}', cache_dir='/srv/models')" \
    && chmod -R a+rX /srv/models

COPY app ./app
COPY prompts ./prompts
COPY --chown=10001 evals ./evals
COPY data ./data

RUN useradd --create-home --uid 10001 app
USER app
ENV HF_HUB_OFFLINE=1
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready')"
CMD ["uvicorn", "app.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
