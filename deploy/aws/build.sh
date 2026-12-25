#!/bin/bash
# Builds and tests the images on this server, for when no ready images are published:
#   sudo bash /opt/shapevio/deploy/aws/build.sh
# Images get the name that setup.sh uses only after every test passed. It works in the background, so a closed browser
# does not stop it. The server switches off three hours after the start, so a forgotten build cannot use up the credit.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Start it with sudo."; exit 1; }
root=$(cd "$(dirname "$0")/../.." && pwd)

if [ "${1:-}" != --here ]; then
  systemctl reset-failed shapevio-build 2>/dev/null || true
  systemd-run --quiet --unit shapevio-build bash "$root/deploy/aws/build.sh" --here
  shutdown -h +180 2>/dev/null
  echo "It works in the background. Ctrl+C only stops the view. See it again with: sudo journalctl -fu shapevio-build"
  exec journalctl -f -n 200 -u shapevio-build
fi

trap '[ $? = 0 ] || echo "NOT READY. A step failed, see above. Nothing was changed for setup.sh."' EXIT
export HOME=${HOME:-/root}
images=${SHAPEVIO_IMAGES:-ghcr.io/saurabhkadamn}
cd "$root"
bash deploy/aws/docker.sh

for part in api web; do
  echo "=== Build $part"
  docker buildx build --progress plain --load -f "deploy/onprem/$part.Dockerfile" -t "$images/shapevio-$part:test" .
done
echo "=== Build the geometry engine and its tests"
docker buildx build --progress plain --load -f deploy/onprem/cad.Dockerfile --target worker -t "$images/shapevio-cad:test" .
docker buildx build --progress plain --load -f deploy/onprem/cad.Dockerfile --target test -t shapevio-cad-tests:test .

echo "=== Test the geometry engine"
result=$(mktemp)
docker run --rm --network none shapevio-cad-tests:test | tee "$result"
tail -n 1 "$result" | grep -q passed
if tail -n 1 "$result" | grep -Eq 'failed|skipped|error'; then exit 1; fi

if [ -e deploy/onprem/.env ]; then
  echo "=== Shapevio is installed on this server, so the test of the whole package is left out. It would disturb it."
else
  echo "=== Test the whole package"
  docker run --rm -v "$root:$root" -w "$root" node:22-bookworm npm ci --no-audit --no-fund
  SHAPEVIO_VERSION=test NODE_IMAGE=node:22-bookworm bash scripts/release/test_server_package.sh
fi

for part in api web cad; do docker tag "$images/shapevio-$part:test" "$images/shapevio-$part:latest"; done
echo "READY. Every test passed. Now run: sudo bash $root/deploy/aws/setup.sh --built-here"
