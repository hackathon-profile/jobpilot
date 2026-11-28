#!/usr/bin/env bash
# Prints SET / MISSING for each variable. Never prints values.
[ -f .env ] && { set -a; . ./.env; set +a; }
for v in GEMINI_API_KEY CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID ANTHROPIC_API_KEY LLM_PROVIDER LLM_MODEL SUPABASE_URL SUPABASE_ANON_KEY SUPABASE_SERVICE_ROLE_KEY SAFETY_MODE; do
  if [ -n "${!v:-}" ]; then echo "$v: SET"; else echo "$v: MISSING"; fi
done
echo "--- tools ---"
python3 --version 2>&1 || echo "python3: MISSING"
node --version 2>&1 || echo "node: MISSING"
npm --version 2>&1 || echo "npm: MISSING"
(python3 -c "import playwright; print('python playwright: installed')" 2>&1 | tail -1) || true
(python3 -c "import fastapi; print('fastapi: installed')" 2>&1 | tail -1) || true
