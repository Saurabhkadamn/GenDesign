# CAD worker: geometry engine, simulation and the assembly solver. It runs with no network.
FROM python:3.12-slim-bookworm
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
