#!/usr/bin/env bash
# One-shot VPS bootstrap for the Money More remote tunnel.
# Run on the Ubuntu VPS (162.35.119.7) as root:
#   curl -fsSL <this-file> | bash
# or paste the whole file into the Interserver web console shell.
#
# This VPS also hosts other production services (MediaMTX streaming +
# AeroTrack ingest + a Caddy on :443). This script COEXISTS with them:
# it never replaces an existing /etc/caddy/Caddyfile — it appends a
# dedicated site block on :8443 and reloads Caddy gracefully.
set -euo pipefail

FRP_VERSION="0.61.2"
VPS_IP="162.35.119.7"
APP_PORT="8443"

echo "==> packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl tar ufw >/dev/null

echo "==> caddy (official repo)"
if ! command -v caddy >/dev/null; then
  apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https >/dev/null
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
    -o /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq caddy >/dev/null
fi

echo "==> frp ${FRP_VERSION}"
if [ ! -x /usr/local/bin/frps ]; then
  tmpdir=$(mktemp -d)
  curl -fsSL "https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/frp_${FRP_VERSION}_linux_amd64.tar.gz" -o "$tmpdir/frp.tgz"
  tar -xzf "$tmpdir/frp.tgz" -C "$tmpdir"
  install -m 0755 "$tmpdir/frp_${FRP_VERSION}_linux_amd64/frps" /usr/local/bin/frps
  rm -rf "$tmpdir"
fi

FRP_TOKEN="$(cat /root/.frps_token 2>/dev/null || true)"
if [ -z "$FRP_TOKEN" ]; then
  FRP_TOKEN="$(head -c 32 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9_-' | head -c 43)"
  echo "$FRP_TOKEN" > /root/.frps_token
  chmod 600 /root/.frps_token
fi

mkdir -p /etc/frp
cat > /etc/frp/frps.toml <<EOF
bindPort = 7000
proxyBindAddr = "127.0.0.1"
auth.token = "${FRP_TOKEN}"
EOF

cat > /etc/systemd/system/frps.service <<'EOF'
[Unit]
Description=frp server
After=network.target

[Service]
ExecStart=/usr/local/bin/frps -c /etc/frp/frps.toml
Restart=always
RestartSec=3
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
EOF

# Coexistence: append our site block only if it is not already present.
# Never overwrite an existing Caddyfile — other tenants' sites live there.
MARK_BEGIN="# --- ${VPS_IP}.nip.io:${APP_PORT} (Money More tunnel) ---"
MARK_END="# --- end Money More tunnel ---"

if [ ! -f /etc/caddy/Caddyfile ]; then
  cat > /etc/caddy/Caddyfile <<EOF
${MARK_BEGIN}
${VPS_IP}.nip.io:${APP_PORT} {
	reverse_proxy 127.0.0.1:8000
}
${MARK_END}
EOF
elif ! grep -q "Money More tunnel" /etc/caddy/Caddyfile; then
  cp -a /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak.$(date +%Y%m%d%H%M%S)"
  cat >> /etc/caddy/Caddyfile <<EOF

${MARK_BEGIN}
${VPS_IP}.nip.io:${APP_PORT} {
	reverse_proxy 127.0.0.1:8000
}
${MARK_END}
EOF
fi

echo "==> firewall"
ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw allow "${APP_PORT}/tcp" >/dev/null
ufw allow 7000/tcp >/dev/null
ufw --force enable >/dev/null

systemctl daemon-reload
systemctl enable --now frps caddy
# Validate before reloading — a bad Caddyfile kills TLS for every tenant.
if caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
  systemctl reload caddy 2>/dev/null || systemctl restart caddy
else
  latest_bak=$(ls -t /etc/caddy/Caddyfile.bak.* 2>/dev/null | head -1)
  if [ -n "$latest_bak" ]; then
    cp -a "$latest_bak" /etc/caddy/Caddyfile
    echo "ERROR: Caddyfile failed validation; restored $latest_bak and left caddy running." >&2
  else
    echo "ERROR: Caddyfile failed validation and no backup exists; caddy left untouched." >&2
  fi
fi

echo
echo "============================================================"
echo "  frps token (paste into tools/remote/frpc.toml auth.token):"
echo "  ${FRP_TOKEN}"
echo "============================================================"
echo "  App URL once the laptop tunnel connects:"
echo "  https://${VPS_IP}.nip.io:${APP_PORT}"
echo "============================================================"
