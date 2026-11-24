#!/usr/bin/env bash
# Install a real TLS certificate (replaces the self-signed one) and reload nginx without downtime.
# Usage: ./scripts/install-cert.sh <fullchain.pem> <privkey.pem>
#
# <fullchain.pem> is the server certificate followed by the intermediate certificates, in that order.
# The old files are kept in certs/previous/. Nothing is changed unless the checks below pass.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose}

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <fullchain.pem> <privkey.pem>" >&2
    exit 2
fi
cert=$1
key=$2

[[ -r "$cert" ]] || { echo "cannot read $cert" >&2; exit 1; }
[[ -r "$key" ]] || { echo "cannot read $key" >&2; exit 1; }

# 1. a certificate that is still valid for at least a week
openssl x509 -in "$cert" -noout -checkend $((7 * 24 * 3600)) > /dev/null \
    || { echo "the certificate is expired or expires within 7 days" >&2; exit 1; }

# 2. the private key belongs to the certificate (works for RSA and EC keys)
cert_pub=$(openssl x509 -in "$cert" -noout -pubkey)
key_pub=$(openssl pkey -in "$key" -pubout)
[[ "$cert_pub" == "$key_pub" ]] || { echo "the private key does not match the certificate" >&2; exit 1; }

# 3. the key has no passphrase (nginx could not start unattended otherwise); step 2 already failed if it had one

mkdir -p certs/previous
if [[ -s certs/tls.crt ]]; then
    cp -p certs/tls.crt certs/previous/tls.crt
    cp -p certs/tls.key certs/previous/tls.key
fi
install -m 0644 "$cert" certs/tls.crt
install -m 0600 "$key" certs/tls.key

openssl x509 -in certs/tls.crt -noout -subject -issuer -enddate

if $COMPOSE ps --status running --services 2> /dev/null | grep -qx nginx; then
    # nginx -t first: a broken config must never be loaded.
    if $COMPOSE exec -T nginx nginx -t && $COMPOSE exec -T nginx nginx -s reload; then
        echo "nginx reloaded with the new certificate"
    else
        echo "nginx rejected the new certificate: restoring the previous one" >&2
        cp -p certs/previous/tls.crt certs/tls.crt
        cp -p certs/previous/tls.key certs/tls.key
        exit 1
    fi
fi

cat << 'NEXT'

Next: check it in a browser, then set HSTS_MAX_AGE=31536000 in .env and run `docker compose up -d`
(HSTS stays off until you are sure the certificate works, because browsers remember it).
NEXT
