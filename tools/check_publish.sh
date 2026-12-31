#!/usr/bin/env bash
# check_publish.sh: run before every push. Fails if anything private would be published.
#
# Checks every file git would publish (tracked + untracked, minus .gitignore):
#   1. personal strings listed in .publish-denylist (one regex per line; that file
#      is git-ignored, so the strings themselves are never published)
#   2. secret-shaped values: API keys, AWS access keys, private keys
#   3. .env files (only .env.example may be published)
#   4. files over 5 MB
#
# Usage (from the repo root, after `git init`):  tools/check_publish.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail=0
files=$(git ls-files --cached --others --exclude-standard)

denylist="${PUBLISH_DENYLIST:-.publish-denylist}"  # can live outside the repo
if [[ ! -f "$denylist" ]]; then
  echo "✗ $denylist is missing: create it with one personal string (regex) per line."
  exit 1
fi

echo "Checking $(echo "$files" | wc -l | tr -d ' ') files that would be published..."

# 1. Personal strings
while IFS= read -r pattern; do
  [[ -z "$pattern" || "$pattern" == \#* ]] && continue
  if hits=$(echo "$files" | tr '\n' '\0' | xargs -0 grep -nIiE -- "$pattern" 2>/dev/null); then
    echo "✗ personal string /$pattern/ found:"; echo "$hits" | sed 's/^/    /'; fail=1
  fi
done < "$denylist"

# 2. Secret-shaped values
secret_re='sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
if hits=$(echo "$files" | tr '\n' '\0' | xargs -0 grep -nIE -- "$secret_re" 2>/dev/null); then
  echo "✗ secret-shaped value found:"; echo "$hits" | sed 's/^/    /'; fail=1
fi

# 3. .env files
if envs=$(echo "$files" | grep -E '(^|/)\.env($|\.)' | grep -v '\.env\.example$'); then
  echo "✗ .env file would be published:"; echo "$envs" | sed 's/^/    /'; fail=1
fi

# 4. Large files
while IFS= read -r f; do
  [[ -f "$f" ]] || continue
  size=$(wc -c < "$f")
  if (( size > 5000000 )); then echo "✗ file over 5 MB: $f ($size bytes)"; fail=1; fi
done <<< "$files"

if (( fail )); then echo "Not ready to publish."; exit 1; fi
echo "✓ Ready to publish: no personal strings, secrets, .env files."
