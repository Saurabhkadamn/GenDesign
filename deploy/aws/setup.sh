#!/bin/bash
# Installs Shapevio on a new Ubuntu 24.04 server, with the database on Supabase online. Run it on the server:
#   sudo bash /opt/shapevio/deploy/aws/setup.sh
# After build.sh, add --built-here to use the images made on this server.
# It asks for the database settings and keeps them only in .env on this server. It is safe to run again.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Start it with sudo."; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../onprem"

bash "$here/docker.sh"

if [ ! -s .env ]; then
  echo "For a database you already use, copy the values from where Shapevio runs now, so that saved AI keys keep working."
  echo "For a new one they are in Supabase, under Project settings, API keys and Database."
  # Whoever prepares the server can write known answers that are not secret (url=, site=, finished_database=yes) in this file.
  url= site= finished_database=
  if [ -f "$here/answers" ]; then . "$here/answers"; fi
  if [ -n "$url" ]; then echo "Project address: $url"; else read -rp "Project address (https://....supabase.co): " url; fi
  read -rp "Publishable key: " public_key
  read -rsp "Secret key (it stays invisible): " secret_key; echo
  database=
  if [ "$finished_database" != yes ]; then
    read -rsp "Database address, postgresql://... Press Enter if the database already has all its tables: " database; echo
  fi
  password=
  if [ -n "$database" ]; then read -rsp "Database password, or Enter when it is already in the address: " password; echo; fi
  read -rsp "MODEL_ENCRYPTION_KEY of the old installation, or Enter for a new database: " old_key; echo
  if [ -z "$site" ]; then
    # A private address for this server, read from AWS. With your own domain, change SITE_ADDRESS in .env later.
    token=$(curl -sf -m 5 -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' || true)
    ip=$(curl -sf -m 5 -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/public-ipv4 || true)
    read -rp "Address of the site [${ip//./-}.sslip.io]: " site
    site=${site:-${ip//./-}.sslip.io}
  fi
  URL="$url" PUBLIC_KEY="$public_key" SECRET_KEY="$secret_key" DATABASE="$database" PASSWORD="$password" OLD_KEY="$old_key" SITE="$site" \
    python3 "$here/make_env.py"
  unset secret_key password database old_key
fi

if [ "${1:-}" = --built-here ]; then
  docker compose --profile https pull https # our own images come from build.sh
else
  docker compose pull
fi
docker compose up -d # waits for the database steps, the geometry engine and the API

cat > /etc/systemd/system/shapevio-switch-off.service <<UNIT
[Unit]
Description=Switch the server off when Shapevio is not used
[Service]
Type=oneshot
ExecStart=/bin/sh $here/switch-off.sh
UNIT
cat > /etc/systemd/system/shapevio-switch-off.timer <<UNIT
[Unit]
Description=Look every five minutes whether Shapevio is used
[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
shutdown -c 2>/dev/null || true # the time limit of build.sh
systemctl enable --now shapevio-switch-off.timer

echo
echo "Shapevio runs at https://$(sed -n 's/^SITE_ADDRESS=//p' .env)"
echo "First time? Create the administrator: cd $PWD && sudo docker compose exec api python create_admin.py"
