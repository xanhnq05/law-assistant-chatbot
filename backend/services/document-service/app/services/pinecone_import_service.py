"""Pinecone import service — Lift from data_import/import_data_pinecone.py.

Multi-level chunking strategy:
    - Article vector  : title + full text (no clause text)
    - Clause vector   : clause text + ALL points gộp vào (parent context)

Metadata mỗi vector chứa ĐẦY ĐỦ id của các cấp cha:
    document_id, chapter_id, article_id, clause_id, point_id=""
  → dùng để truy xuất Neo4j sau khi retrieval.
"""
from __future__ import annotations

import logging
import os
import time
import unicodedata
import hashlib
import json
import math
from collections import Counter
from app.services.vector_units import _iter_articles, build_units
from app.services.document_integrity import validate_document_integrity
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from pinecone import Pinecone

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

from app.core.config import (
    PINECONE_API_KEY,
    PINECONE_INDEX_NAME,
)

log = logging.getLogger("document-service.pinecone_import")

EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
EMBEDDING_DIM = 384
EMBEDDING_BATCH = 32


def _safe_id(raw_id: Optional[str]) -> str:
    """Pinecone requires ASCII vector IDs."""
    if not raw_id:
        return ""
    s = raw_id.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return s


class HFEmbedder:
    """Sentence-transformer wrapper."""
    def __init__(self, model: str = EMBEDDING_MODEL, batch_size: int = EMBEDDING_BATCH, *, local_snapshot=None):
        if SentenceTransformer is None:
            raise ImportError("sentence-transformers not installed. Run: pip install sentence-transformers")
        log.info("Loading model: %s ...", model)
        if local_snapshot is None:
            self.model = SentenceTransformer(model)
        else:
            self.model = SentenceTransformer(str(local_snapshot), local_files_only=True, trust_remote_code=False,
                                             model_kwargs={"use_safetensors": True})
        self.batch_size = batch_size

    def embed(self, texts: List[str]) -> List[List[float]]:
        token_ids = self.model.tokenizer(texts, truncation=False, padding=False)["input_ids"]
        limit = self.model.max_seq_length
        self.last_text_diagnostics = [{"tokens": len(ids), "model_max_tokens": limit,
                                      "truncated": len(ids) > limit} for ids in token_ids]
        embeddings = self.model.encode(
            texts,
            batch_size=self.batch_size,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return embeddings.tolist()


class PineconeImportService:
    """Service import law.json → vectors vào Pinecone."""

    def __init__(
        self,
        index_name: Optional[str] = None,
        api_key: Optional[str] = None,
        embedder: Optional[HFEmbedder] = None,
    ):
        api_key = api_key or PINECONE_API_KEY
        if not api_key:
            raise ValueError("Missing PINECONE_API_KEY")
        self._pc = Pinecone(api_key=api_key)
        self._index_name = index_name or PINECONE_INDEX_NAME or "law-rag-v1"
        self._embedder = embedder
        self._index = None

    @property
    def index(self):
        if self._index is None:
            self._index = self._pc.Index(self._index_name)
        return self._index

    def ensure_index(self, dim: int = EMBEDDING_DIM) -> None:
        existing = {ix.name for ix in self._pc.list_indexes()}
        if self._index_name in existing:
            log.info("Pinecone index '%s' already exists.", self._index_name)
            return
        log.info("Creating Pinecone index '%s' (dim=%d)...", self._index_name, dim)
        self._pc.create_index(
            name=self._index_name,
            dimension=dim,
            metric="cosine",
            spec={"serverless": {"cloud": "aws", "region": "us-east-1"}},
        )
        # Wait for ready
        for _ in range(30):
            if self._index_name in {ix.name for ix in self._pc.list_indexes()}:
                try:
                    desc = self._pc.describe_index(self._index_name)
                    if getattr(desc, "status", {}).get("ready", True):
                        break
                except Exception:
                    pass
            time.sleep(2)
        log.info("Index '%s' ready.", self._index_name)

    def import_document(
        self,
        document: Dict[str, Any],
        namespace: str = "",
        batch_size: int = 100,
    ) -> int:
        """Import 1 document vào Pinecone.

        Returns số vectors đã upsert.
        """
        report = self.import_document_detailed(document, namespace=namespace, batch_size=batch_size)
        if not report["indexing_complete"] and report["expected_units"]:
            raise ValueError("PINECONE_IMPORT_INCOMPLETE: " + str(report["errors"]))
        return report["successful_vectors"]

    def import_document_detailed(self, document, namespace="", batch_size=100):
        """Acknowledged writes only; not a query-visibility or stale-vector guarantee."""
        units = build_units([document])
        expected = sum(1 + len(a.get("clauses") or []) for a, _ in _iter_articles(document.get("chapters") or []))
        report = dict(expected_units=expected, generated_units=len(units), attempted_vectors=0,
            successful_vectors=0, failed_vectors=0, skipped_units=expected-len(units), duplicate_ids=[],
            metadata_truncated=0, indexing_complete=False, errors=[], namespace=namespace,
            index_name=self._index_name, model=EMBEDDING_MODEL, dimension=EMBEDDING_DIM,
            retry_attempts=0, stale_vectors_checked=False, vectors=[], batches=[])
        report["embedding_text_diagnostics"] = []
        report["reader_namespace_compatible"] = namespace in ("", "__default__")
        self.last_import_report = report
        try:
            if not isinstance(batch_size, int) or not 1 <= batch_size <= 1000:
                raise ValueError("INVALID_BATCH_SIZE")
            if not isinstance(namespace, str) or not namespace.isascii() or "\x00" in namespace or len(namespace)>512:
                raise ValueError("INVALID_NAMESPACE")
            ids = [f"{u['type']}:{_safe_id(u['document_id'])}:{_safe_id(u['id'])}" for u in units]
            report["duplicate_ids"] = [key for key, n in Counter(ids).items() if n>1]
            if report["duplicate_ids"]: raise ValueError("DUPLICATE_VECTOR_IDS")
            validate_document_integrity(document)
            for u, vector_id in zip(units, ids):
                # Do not silently change the deployed ID format. Lossy IDs require migration approval.
                if any(not isinstance(u[k],str) or not u[k] or _safe_id(u[k]) != u[k]
                       or ":" in u[k] or "\x00" in u[k] for k in ("document_id","id")):
                    raise ValueError("ID_MIGRATION_REQUIRED: " + str(u["id"]))
                if len(vector_id)>512: raise ValueError("ID_MIGRATION_REQUIRED: ID_TOO_LONG")
            if not units: return report
            desc = self._pc.describe_index(self._index_name)
            dim = desc.get("dimension") if isinstance(desc, dict) else getattr(desc,"dimension",None)
            if dim != EMBEDDING_DIM: raise ValueError("INDEX_DIMENSION_MISMATCH")
            status = desc.get("status", {}) if isinstance(desc, dict) else getattr(desc,"status",{})
            if status.get("ready") is not True: raise ValueError("INDEX_NOT_READY")
            if self._embedder is None: self._embedder = HFEmbedder()
            source_hash = hashlib.sha256(json.dumps(document,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            for start in range(0,len(units),batch_size):
                batch = units[start:start+batch_size]
                try:
                    values = self._embedder.embed([u["text"] for u in batch])
                    diagnostics = getattr(self._embedder, "last_text_diagnostics", None)
                    if isinstance(diagnostics, list):
                        report["embedding_text_diagnostics"].extend(diagnostics)
                    if len(values)!=len(batch): raise ValueError("EMBEDDING_CARDINALITY_MISMATCH")
                    if any(len(v)!=EMBEDDING_DIM or not all(math.isfinite(x) for x in v) for v in values):
                        raise ValueError("EMBEDDING_DIMENSION_OR_VALUES_INVALID")
                    records=[]
                    for u, vector_id, vector in zip(batch,ids[start:start+batch_size],values):
                        metadata = self._metadata(u, source_hash, document["document"])
                        report["metadata_truncated"] += int(metadata["metadata_truncated"])
                        report["vectors"].append({"vector_id":vector_id,"raw_node_id":u["id"],
                            "embedding_chars":len(u["text"]),"metadata":metadata})
                        records.append((vector_id,vector,metadata))
                    # Bound request payload as well as per-record metadata (2 MB API limit).
                    groups=[]; group=[]; size=0
                    for record in records:
                        n=len(json.dumps(record,ensure_ascii=False,allow_nan=False).encode())
                        if n>1900000: raise ValueError("VECTOR_REQUEST_TOO_LARGE")
                        if group and size+n>1900000: groups.append(group);group=[];size=0
                        group.append(record);size+=n
                    if group: groups.append(group)
                    for group in groups:
                        report["attempted_vectors"] += len(group)
                        try:
                            response=None
                            for attempt in range(3):
                                try:
                                    response=self.index.upsert(vectors=group,namespace=namespace)
                                    break
                                except Exception as exc:
                                    retryable=isinstance(exc,(TimeoutError,ConnectionError)) or getattr(exc,"status",None) in (429,500,502,503,504)
                                    if not retryable or attempt==2: raise
                                    report["retry_attempts"]+=1
                                    time.sleep(0.25*(2**attempt))
                            count=response.get("upserted_count") if isinstance(response,dict) else getattr(response,"upserted_count",None)
                            if not isinstance(count,int) or isinstance(count,bool) or not 0<=count<=len(group):
                                raise ValueError("UPSERT_ACK_INVALID")
                            report["successful_vectors"]+=count
                            report["batches"].append({"attempted":len(group),"acknowledged":count})
                            if count!=len(group): report["errors"].append("PARTIAL_UPSERT_ACK")
                        except Exception as exc:
                            report["errors"].append(str(exc))
                            report["batches"].append({"attempted":len(group),"acknowledged":0,"outcome":"unknown_or_failed"})
                except Exception as exc:
                    report["errors"].append(str(exc))
        except Exception as exc:
            report["errors"].append(str(exc))
        finally:
            report["failed_vectors"] = len(units)-report["successful_vectors"]
            report["indexing_complete"] = bool(expected and expected==len(units)==report["successful_vectors"] and not report["errors"])
        return report

    @staticmethod
    def _metadata(unit, source_hash, law):
        keys = ("type", "document_id", "chapter_id", "article_id", "clause_id", "point_id",
                "document_type", "document_number", "issuing_authority", "date_enacted",
                "chapter_number", "chapter_title", "article_number", "article_title", "clause_number")
        meta = {k: str(unit.get(k) or "") for k in keys}
        originals = {k: unit.get(k) or "" for k in ("clause_text","points_text","text")}
        meta.update({k:v[:8000] for k,v in originals.items()})
        meta.update(raw_node_id=unit["id"], source_artifact=unit["document_id"]+"/structured/law.json",
            source_json_sha256=source_hash, embedding_text_sha256=hashlib.sha256(unit["text"].encode()).hexdigest(),
            metadata_truncated=any(len(v)>8000 for v in originals.values()),
            source_text_lookup="Neo4j node by raw_node_id; current law.json with source_json_sha256",
            date_effective=law.get("date_effective") or "", status=law.get("status") or "")
        # 8000 characters per field is not an aggregate UTF-8 byte bound.
        while len(json.dumps(meta,ensure_ascii=False).encode())>40000:
            key=max(originals,key=lambda k:len(meta[k].encode()))
            if not meta[key]: raise ValueError("IDENTITY_METADATA_TOO_LARGE")
            meta[key]=meta[key][:len(meta[key])//2]
            meta["metadata_truncated"]=True
        return meta

    def import_relationships_units(
        self,
        document: Dict[str, Any],
        namespace: str = "",
        batch_size: int = 100,
    ) -> int:
        """Import additional relationship-context units (optional, future)."""
        return 0

    def _upsert_units(
        self,
        units: List[Dict[str, Any]],
        namespace: str = "",
        batch_size: int = 100,
    ) -> int:
        """Embed + upsert units vào Pinecone (theo batch)."""
        raise ValueError("Use import_document for integrity validation and detailed accounting")

    def delete_document(self, law_id: str, namespace: str = "") -> int:
        """Xoá tất cả vectors thuộc 1 document_id.

        Returns số vectors đã xoá (best-effort).
        """
        # Build filter for document_id
        try:
            self.index.delete(
                filter={"document_id": {"$eq": law_id}},
                namespace=namespace,
            )
            log.info("Pinecone delete filter document_id=%s OK", law_id)
            return 1
        except Exception as exc:
            log.exception("Pinecone delete failed: %s", exc)
            return 0


# Standalone helper
def get_pinecone_service() -> PineconeImportService:
    return PineconeImportService()
