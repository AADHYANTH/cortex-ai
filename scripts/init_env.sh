#!/usr/bin/env bash
# Create a local .env from .env.example with generated secrets.
# Refuses to overwrite an existing .env.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
target="$root/.env"

if [[ -f "$target" ]]; then
  echo ".env already exists; leaving it untouched." >&2
  exit 0
fi

secret_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
postgres_password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"

python3 - "$root/.env.example" "$target" "$secret_key" "$postgres_password" <<'PY'
import sys

source, target, secret_key, postgres_password = sys.argv[1:5]
values = {"SECRET_KEY": secret_key, "POSTGRES_PASSWORD": postgres_password}
lines = []
for line in open(source, encoding="utf-8"):
    key = line.split("=", 1)[0].strip()
    if key in values and line.startswith(key + "="):
        line = f"{key}={values[key]}\n"
    lines.append(line)
open(target, "w", encoding="utf-8").write("".join(lines))
PY

chmod 600 "$target"
echo "Wrote .env with generated SECRET_KEY and POSTGRES_PASSWORD."
echo "Update LLM_* and EMBEDDING_* before using a hosted model."
