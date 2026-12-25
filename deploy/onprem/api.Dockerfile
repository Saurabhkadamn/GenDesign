FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source=https://github.com/Saurabhkadamn/GenDesign
RUN pip install --no-cache-dir uv==0.9.18 && useradd --uid 10001 --create-home forma \
    && install -d -o 10001 -g 10001 -m 700 /work \
    && install -d -o 10001 -g 10001 -m 755 /work/boxes /work/workers
WORKDIR /app
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python3.12 --no-cache
COPY apps/api/forma_api ./forma_api
COPY supabase/migrations ./migrations
COPY deploy/onprem/setup_database.py deploy/onprem/create_admin.py ./
USER 10001
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1
# One process: background jobs run inside it.
CMD ["uvicorn", "forma_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
