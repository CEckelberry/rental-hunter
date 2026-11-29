#!/usr/bin/env bash
# One-shot GitHub setup using your local gh CLI:
#   create repo + push, enable Pages, set DASHBOARD_URL, prompt for each secret, kick off the first run.
# Usage (from the unzipped rental-hunter folder):   ./scripts/bootstrap.sh [--private]
set -euo pipefail

VISIBILITY="--public"
[[ "${1:-}" == "--private" ]] && VISIBILITY="--private"   # Pages on private repos needs GitHub Pro

command -v gh >/dev/null || { echo "gh CLI not found: brew install gh"; exit 1; }
gh auth status >/dev/null 2>&1 || gh auth login
OWNER="$(gh api user -q .login)"
REPO="rental-hunter"
SLUG="$OWNER/$REPO"
URL="https://$(echo "$OWNER" | tr '[:upper:]' '[:lower:]').github.io/$REPO/"

cd "$(dirname "$0")/.."

echo "==> Repo $SLUG"
if gh repo view "$SLUG" >/dev/null 2>&1; then
  git remote get-url origin >/dev/null 2>&1 || git remote add origin "https://github.com/$SLUG.git"
  git push -u origin main
else
  gh repo create "$SLUG" $VISIBILITY --source . --remote origin --push \
    --description "Automated Silicon Valley rental search for Cole, Mia & Willy"
fi

echo "==> GitHub Pages (source: GitHub Actions)"
gh api -X POST "repos/$SLUG/pages" -f build_type=workflow >/dev/null 2>&1 \
  || gh api -X PUT "repos/$SLUG/pages" -f build_type=workflow >/dev/null 2>&1 \
  || echo "   (couldn't enable Pages automatically: Settings > Pages > Source: GitHub Actions)"

echo "==> Variable DASHBOARD_URL=$URL"
gh variable set DASHBOARD_URL --repo "$SLUG" --body "$URL"

echo "==> Secrets (paste each value when asked; input is hidden; Enter on an empty value skips)"
for name in ANTHROPIC_API_KEY WALKSCORE_API_KEY GMAIL_ADDRESS GMAIL_APP_PASSWORD DIGEST_TO; do
  if gh secret list --repo "$SLUG" | awk '{print $1}' | grep -qx "$name"; then
    read -r -p "   $name already set. Replace it? [y/N] " yn
    [[ "$yn" =~ ^[Yy]$ ]] || continue
  fi
  read -r -s -p "   $name: " val; echo
  [[ -z "$val" ]] && { echo "   skipped $name"; continue; }
  printf '%s' "$val" | gh secret set "$name" --repo "$SLUG"
  unset val
done

echo "==> First run"
read -r -p "   Start the workflow now? [Y/n] " go
if [[ ! "$go" =~ ^[Nn]$ ]]; then
  gh workflow run rental-hunt --repo "$SLUG"
  sleep 5
  gh run watch --repo "$SLUG" "$(gh run list --repo "$SLUG" --workflow rental-hunt --limit 1 --json databaseId -q '.[0].databaseId')" || true
fi

echo
echo "Done. Dashboard: $URL (first deploy takes a minute or two)"
echo "Repo:      https://github.com/$SLUG"
