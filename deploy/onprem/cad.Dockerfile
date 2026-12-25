# CAD worker: geometry engine, simulation and the assembly solver. It runs with no network.
FROM python:3.12-slim-bookworm AS worker
LABEL org.opencontainers.image.source=https://github.com/Saurabhkadamn/GenDesign
RUN apt-get update && apt-get install -y --no-install-recommends g++ cmake git make ca-certificates \
      libgl1 libglib2.0-0 libxrender1 libxext6 libsm6 libfontconfig1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin cad \
    && pip install --no-cache-dir uv==0.9.18
WORKDIR /opt/forma
COPY runtimes/python/pyproject.toml runtimes/python/uv.lock ./
RUN UV_PYTHON_DOWNLOADS=never uv sync --locked --no-dev --python /usr/local/bin/python3.12 --no-cache
# The assembly solver is built from its reviewed, pinned source. CMake checks the commit and the file hash.
COPY runtimes/native /tmp/native
RUN cmake -S /tmp/native -B /tmp/build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/forma/native \
    && cmake --build /tmp/build --parallel 4 && cmake --install /tmp/build && rm -rf /tmp/build /tmp/native
COPY runtimes/python/*.py ./
RUN .venv/bin/python -I runtime_identity.py attest \
    && install -d -o 10001 -g 10001 -m 700 /work \
    && install -d -o 10001 -g 10001 -m 755 /work/boxes /work/workers
CMD ["/opt/forma/.venv/bin/python", "-u", "/opt/forma/cad_worker.py", "--root", "/work", "--single"]

# The same engine with its tests: docker build --target test. It is never published.
FROM worker AS test
RUN UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/forma/.venv uv sync --locked --python /usr/local/bin/python3.12 --no-cache
COPY runtimes/python/*.py /qualification/runtimes/python/
COPY runtimes/python/tests /qualification/runtimes/python/tests
COPY fixtures/native-fourbar.json /qualification/fixtures/
COPY apps/api/forma_api/studio/feature_catalog.json /qualification/apps/api/forma_api/studio/
WORKDIR /qualification/runtimes/python
ENV FORMA_NATIVE_TEST_BINARY=/opt/forma/native/forma-assembly OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
CMD ["/opt/forma/.venv/bin/python", "-m", "pytest", "tests", "-q", "--tb=short", "-rs"]
