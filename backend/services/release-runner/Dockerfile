# syntax=docker/dockerfile:1.6
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHON_DOTENV_DISABLED=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    LANGSMITH_TRACING=false \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/verifier/backend/services
COPY release-runner/requirements.txt /opt/verifier/requirements.txt
RUN python -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu' \
    && python -m pip install -r /opt/verifier/requirements.txt \
    && python -m pip check

COPY release-runner/runner.py release-runner/mongo_reader.py release-runner/neo4j_reader.py release-runner/pinecone_reader.py release-runner/supabase_reader.py release-runner/peer_access.py release-runner/reservation_store.py release-runner/g4p_bootstrap.py release-runner/local_catalog.py release-runner/local_release.py release-runner/local_publication_cli.py ./release-runner/
COPY release_verifier.py release_verifier_access.py ./
COPY document-service/app/services/release_contract.py document-service/app/services/revision_embedding.py document-service/app/services/vector_units.py ./document-service/app/services/
COPY rag-service/app/__init__.py ./rag-service/app/
COPY rag-service/app/core/config.py rag-service/app/core/models.py ./rag-service/app/core/
COPY rag-service/app/rag/__init__.py rag-service/app/rag/admission.py rag-service/app/rag/catalog_adapter.py rag-service/app/rag/context.py rag-service/app/rag/evidence_integrity.py rag-service/app/rag/granular.py rag-service/app/rag/provenance.py rag-service/app/rag/publication_reader.py rag-service/app/rag/revision_preview.py rag-service/app/rag/revision_preview_identity.py rag-service/app/rag/revision_preview_store.py rag-service/app/rag/selection.py ./rag-service/app/rag/
COPY rag-service/app/rag/prompts/__init__.py rag-service/app/rag/prompts/cleaner.py rag-service/app/rag/prompts/generator.py ./rag-service/app/rag/prompts/
COPY rag-service/app/rag/schemas/__init__.py rag-service/app/rag/schemas/legal_context.py ./rag-service/app/rag/schemas/
COPY rag-service/app/rag/steps/__init__.py rag-service/app/rag/steps/cleaner.py rag-service/app/rag/steps/context_builder.py rag-service/app/rag/steps/embedding.py rag-service/app/rag/steps/expansion.py rag-service/app/rag/steps/generator.py rag-service/app/rag/steps/lexical.py rag-service/app/rag/steps/policy.py rag-service/app/rag/steps/retrieval.py rag-service/app/rag/steps/scope.py rag-service/app/rag/steps/source_lookup.py ./rag-service/app/rag/steps/

# The runner and the installed code are owned by root and used by an unprivileged process.
USER 10001:10001
ENTRYPOINT ["python", "-I", "/opt/verifier/backend/services/release-runner/runner.py"]
