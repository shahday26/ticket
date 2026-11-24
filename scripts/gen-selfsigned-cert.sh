#!/usr/bin/env bash
# Create a self-signed TLS certificate for the test server (browsers will warn).
# Usage: ./scripts/gen-selfsigned-cert.sh [hostname-or-ip ...]
# Replace certs/ with a real certificate when a domain is available.
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p certs

if [[ -s certs/tls.crt && -s certs/tls.key ]]; then
    echo "keep    certs/tls.crt (already exists; delete it to regenerate)"
    exit 0
fi

names=("localhost" "$@")
san="DNS:localhost,IP:127.0.0.1"
for n in "${names[@]:1}"; do
    if [[ $n =~ ^[0-9.]+$ ]]; then san+=",IP:${n}"; else san+=",DNS:${n}"; fi
done

openssl req -x509 -newkey rsa:4096 -sha256 -days 365 -nodes \
    -keyout certs/tls.key -out certs/tls.crt \
    -subj "/CN=${names[1]:-localhost}" \
    -addext "subjectAltName=${san}"
chmod 0644 certs/tls.crt
chmod 0600 certs/tls.key
echo "created certs/tls.crt (valid 365 days, SAN: ${san})"
