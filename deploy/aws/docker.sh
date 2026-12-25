#!/bin/bash
# Installs Docker on Ubuntu when it is missing. build.sh and setup.sh use it.
set -euo pipefail
if ! docker compose version >/dev/null 2>&1 || ! docker buildx version >/dev/null 2>&1; then
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io docker-compose-v2 docker-buildx
fi
