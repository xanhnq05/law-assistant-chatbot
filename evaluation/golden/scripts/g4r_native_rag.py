"""Run the existing RAG service on loopback with private in-process evaluation memory."""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import sys


def main() -> None:
    from dotenv import load_dotenv
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--port", default=18003, type=int)
    parser.add_argument("--embedding-snapshot", type=Path)
    parser.add_argument("--windows-transport", action="store_true",
                        help="Use the trusted Windows TLS store and DNS over HTTPS in this process")
    args = parser.parse_args()
    load_dotenv(args.repo / "backend/.env", override=True)
    if args.windows_transport:
        from g4r_preflight import resolve_mongo_seeds, use_windows_trust

        use_windows_trust()
        os.environ["MONGODB_URI"] = resolve_mongo_seeds(os.environ["MONGODB_URI"])
    os.environ["RAG_SERVICE_PORT"] = str(args.port)
    # Keep evaluation traces local. The actual Groq, Pinecone, Neo4j and
    # MongoDB readiness settings are loaded unchanged from backend/.env.
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["LANGSMITH_TRACING"] = "false"
    if args.embedding_snapshot:
        os.environ["EMBEDDING_LOCAL_SNAPSHOT"] = str(args.embedding_snapshot.resolve(strict=True))
    sys.path.insert(0, str(args.repo / "backend/services/rag-service"))

    from app.api.routes.chat import engine
    from app.core import config
    from app.main import app
    from app.rag import memory

    # Install the same Memory Manager with persistence omitted for this process.
    memory._memory_singleton = memory.ConversationMemory(mongo_uri=None)
    logging.getLogger("uvicorn.access").setLevel(logging.CRITICAL)

    @app.get("/__g4r/ready", include_in_schema=False)
    def evaluation_readiness():
        model = engine.get_embedder()
        return {"engine_ready": all(resource is not None for resource in (
                    engine.get_llm(), model, engine.get_neo_driver(), engine.get_pinecone_index())),
                "service": "rag-service", "transport": "native_loopback",
                "memory": "isolated_process", "provider": "Groq",
                "model_main": config.GROQ_MODEL, "model_fast": config.GROQ_MODEL_FAST,
                "embedding_model": config.EMBEDDING_MODEL,
                "embedding_dimension": model.get_sentence_embedding_dimension() if model else None,
                "reranker_enabled": config.RERANKER_ENABLED,
                "temperature": config.GROQ_TEMPERATURE,
                "windows_transport": args.windows_transport,
                "b7_llm_enabled": config.VERIFIER_LLM_ENABLED,
                "b8_enabled": config.FOLLOWUP_ENABLED}

    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Report only the class. Exception bodies may include connection data.
        raise SystemExit(f"Native RAG startup failure: {type(exc).__name__}") from None
