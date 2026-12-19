#!/usr/bin/env bash
set -euo pipefail

# Run once on a fresh Ubuntu ARM VM as the ubuntu user:
#   bash deploy/bootstrap-ubuntu.sh
# It installs Docker/Compose and host firewall rules. It does not create an
# Oracle account, open Oracle security-list rules, or deploy the app.
if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "Warning: expected Oracle A1 ARM64 (aarch64), found $(uname -m)." >&2
fi

sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  ca-certificates curl docker.io docker-compose-v2 fail2ban git \
  unattended-upgrades ufw
sudo systemctl enable --now docker fail2ban
sudo usermod -aG docker "$USER"

# Allow SSH before enabling UFW so this script cannot lock out the operator.
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw --force enable
sudo ufw status verbose

echo "Bootstrap complete. Log out and back in so docker group membership applies."
echo "Oracle security list/NSG must separately allow only 22, 80 and 443."
