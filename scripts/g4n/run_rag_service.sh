#!/usr/bin/env bash
# TASK07G4N — runtime launcher for the real-LLM Golden 13 evaluation.
# Starts rag-service (image verified by G4M) with real Groq credentials and
# cloud Pinecone/Neo4j in READ-ONLY mode. No publication catalog, no cloud writes.
#
# Usage:
#   bash scripts/g4n/run_rag_service.sh
#
# Environment overrides:
#   G4N_IMAGE       docker image tag (default: tro-ly-luat/rag-service:g4m-check)
#   G4N_CONTAINER   container name (default: codex-g4n-rag)
#   G4N_PORT        host port (default: 8103)
#   G4N_ENV_FILE    env file (default: backend/.env)
#   G4N_MEMORY_DB   isolated conversation-memory database name

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

G4N_IMAGE="${G4N_IMAGE:-tro-ly-luat/rag-service:g4m-check}"
G4N_CONTAINER="${G4N_CONTAINER:-codex-g4n-rag}"
G4N_PORT="${G4N_PORT:-8103}"
G4N_ENV_FILE="${G4N_ENV_FILE:-backend/.env}"
G4N_MEMORY_DB="${G4N_MEMORY_DB:-rag_memory_g4n_eval}"

if [ ! -f "$G4N_ENV_FILE" ]; then
  echo "ERROR: env file not found: $G4N_ENV_FILE" >&2
  exit 1
fi

# Remove any previous container with the same name (evaluation-only runtime).
if docker ps -a --format '{{.Names}}' | grep -qx "$G4N_CONTAINER"; then
  docker rm -f "$G4N_CONTAINER" >/dev/null
fi

# Evaluation runtime configuration (overrides applied by `docker run -e`):
#  - PUBLICATION_CATALOG_ENABLED=false : legacy corpus only (151/168/236), no 184
#  - RERANKER_ENABLED=false            : shipped default configuration
#  - VERIFIER_LLM_ENABLED=true         : B7 hybrid rule + LLM judge
#  - FOLLOWUP_ENABLED=true             : B8 must run for the evaluation
#  - MONGODB_DB_NAME                   : isolated evaluation memory database
echo "Image      : $G4N_IMAGE"
echo "Container  : $G4N_CONTAINER"
echo "Port       : $G4N_PORT"
echo "Env file   : $G4N_ENV_FILE"
echo "Memory DB  : $G4N_MEMORY_DB"

docker run -d \
  --name "$G4N_CONTAINER" \
  --network tlpl-net \
  -p "127.0.0.1:${G4N_PORT}:8003" \
  --env-file "$G4N_ENV_FILE" \
  -e PUBLICATION_CATALOG_ENABLED=false \
  -e RERANKER_ENABLED=false \
  -e VERIFIER_LLM_ENABLED=true \
  -e FOLLOWUP_ENABLED=true \
  -e MONGODB_DB_NAME="$G4N_MEMORY_DB" \
  -e LOG_LEVEL=INFO \
  "$G4N_IMAGE" \
  uvicorn app.main:app --host 0.0.0.0 --port 8003 --app-dir /home/app

echo "Container started. Waiting for readiness ..."
for _ in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:${G4N_PORT}/" >/dev/null 2>&1; then
    echo "READY: http://127.0.0.1:${G4N_PORT}/"
    exit 0
  fi
  sleep 2
done

echo "ERROR: rag-service did not become ready in time." >&2
docker logs --tail 120 "$G4N_CONTAINER" >&2 || true
exit 1
