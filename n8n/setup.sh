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

credential=$(mktemp)
trap 'rm -f "$credential"' EXIT

node -e '
  console.log(JSON.stringify([{
    id: "workflowSecret01",
    name: "Workflow secret",
    type: "httpHeaderAuth",
    data: { name: "X-Workflow-Secret", value: process.env.WORKFLOW_SECRET },
  }, {
    id: "webhookToken0001",
    name: "Webhook token check",
    type: "jwtAuth",
    data: { keyType: "passphrase", secret: process.env.WORKFLOW_SECRET, algorithm: "HS256" },
  }]));
' > "$credential"

n8n import:credentials --input="$credential"
n8n import:workflow --input=/setup/competitive-analysis.json
n8n publish:workflow --id=competitiveAnal1
