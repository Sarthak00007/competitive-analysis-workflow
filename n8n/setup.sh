#!/bin/sh
# Loads the credentials and the workflow into n8n.
# Secrets come from the environment, so they are never in the workflow JSON.
set -eu
umask 077

# On a new install, n8n creates the key that encrypts credentials only during
# "n8n start", so start it once before importing anything.
marker=/home/node/.n8n/.first-start-done
if [ ! -f "$marker" ]; then
  n8n start &
  pid=$!
  until wget -q -O /dev/null http://127.0.0.1:5678/healthz/readiness; do
    kill -0 "$pid"  # Stops the script if n8n has crashed.
    sleep 1
  done
  kill "$pid"
  wait "$pid" || true
  touch "$marker"
fi

credentials=$(mktemp)
trap 'rm -f "$credentials"' EXIT

node -e '
  const header = (id, name, header, value) =>
    ({ id, name, type: "httpHeaderAuth", data: { name: header, value } });
  console.log(JSON.stringify([
    header("workflowSecret01", "Workflow secret", "X-Workflow-Secret", process.env.WORKFLOW_SECRET),
    header("geminiApiKey0001", "Gemini API key", "x-goog-api-key", process.env.GEMINI_API_KEY),
    {
      id: "webhookToken0001",
      name: "Webhook token check",
      type: "jwtAuth",
      data: { keyType: "passphrase", secret: process.env.WORKFLOW_SECRET, algorithm: "HS256" },
    },
  ]));
' > "$credentials"

n8n import:credentials --input="$credentials"
n8n import:workflow --input=/setup/competitive-analysis.json
n8n publish:workflow --id=competitiveAnal1
