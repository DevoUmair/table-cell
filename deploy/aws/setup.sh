#!/usr/bin/env bash
# Prepares a new Ubuntu 24.04 server: installs Docker and turns on security updates.
# Run it once:  sudo bash deploy/aws/setup.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run this with sudo." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl unattended-upgrades

install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Keep container logs from filling the disk.
if [[ ! -e /etc/docker/daemon.json ]]; then
  echo '{"log-driver": "local", "log-opts": {"max-size": "20m", "max-file": "3"}}' \
    > /etc/docker/daemon.json
  systemctl restart docker
fi

if [[ -n "${SUDO_USER:-}" ]]; then
  usermod -aG docker "$SUDO_USER"
  echo "Done. Sign out and in again, so that $SUDO_USER can use Docker."
fi
