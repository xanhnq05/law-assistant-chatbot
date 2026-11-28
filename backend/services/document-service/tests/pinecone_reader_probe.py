"""Exercise the RAG reader in its own app namespace against a fake index."""
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch


def deny_network(*args, **kwargs):
    raise AssertionError("The writer-reader contract test is offline")


def read_scenario(scenario):
    # Reload only these modules to evaluate the environment of a fresh reader.
    from app.core import config
    from app.rag import engine
    from app.rag.steps import embedding, retrieval

    overrides = {"GROQ_API_KEY": "synthetic", "PINECONE_API_KEY": "synthetic"}
    with patch.dict(os.environ, overrides):
        for name, value in scenario["environment"].items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        for module in (config, engine, retrieval):
            importlib.reload(module)

    vectors = scenario["vectors"]

    def query(*, namespace, vector, **kwargs):
        assert len(vector) == config.EMBEDDING_DIM
        matches = [SimpleNamespace(id=item["id"], score=0.9, metadata=item["metadata"])
                   for item in vectors if item["namespace"] == namespace]
        return SimpleNamespace(matches=matches)

    index = Mock()
    index.query.side_effect = query
    pinecone = Mock()
    pinecone.describe_index.return_value = {"dimension": scenario["writer_dimension"]}
    pinecone.Index.return_value = index
    model = Mock()
    model.get_sentence_embedding_dimension.return_value = scenario["writer_dimension"]
    model.encode.return_value = [SimpleNamespace(tolist=lambda: [0.0] * scenario["writer_dimension"])]
    rag = engine.RagEngine()
    observed = {"configured_model": config.EMBEDDING_MODEL, "dimension": config.EMBEDDING_DIM}

    with (patch.object(engine, "ChatGroq"), patch.object(engine, "get_neo4j_client"),
          patch.object(engine, "Pinecone", return_value=pinecone) as connect_index,
          patch.object(engine, "SentenceTransformer", return_value=model) as load_encoder,
          patch.object(rag, "neo_session"), patch.object(retrieval, "lexical_search", return_value=[])):
        try:
            rag.init()
        except ValueError as exc:
            assert exc.args == ("WRITER_READER_EMBEDDING_CONFIG_MISMATCH",)
            load_encoder.assert_not_called()
            connect_index.assert_not_called()
            index.query.assert_not_called()
            return observed | {"rejected": exc.args[0]}

        vector = embedding.step_embed_question(rag, "SYNTHETIC")
        cleaned = {"intent": "general_info"}
        retrieval.step_retrieve_hybrid(rag, cleaned, vector, query_text="SYNTHETIC")
        rag.close()
        index.query.assert_called_once()
        return observed | {
            "index": pinecone.Index.call_args.args[0],
            "loaded_model": load_encoder.call_args.args[0],
            "normalize_embeddings": model.encode.call_args.kwargs["normalize_embeddings"],
            "namespace": index.query.call_args.kwargs["namespace"],
            "matches": cleaned["retrieval_trace"]["vector_candidates"],
        }


if __name__ == "__main__":
    socket.socket.connect = socket.socket.connect_ex = socket.socket.sendto = socket.getaddrinfo = deny_network
    sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
    # The constructor calls are mocked below. A Document-only test install
    # does not need a Groq SDK or a loaded model to check this contract.
    sys.modules["langchain_groq"] = SimpleNamespace(ChatGroq=Mock())
    sys.modules["sentence_transformers"] = SimpleNamespace(SentenceTransformer=Mock())
    with patch("dotenv.load_dotenv"):
        print(json.dumps([read_scenario(item) for item in json.load(sys.stdin)]))
