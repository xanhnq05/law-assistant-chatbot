"""
B3 - Embedding câu hỏi.

Sử dụng sentence-transformers đã load sẵn trong engine.embedder.
Trả về vector normalized (cho cosine similarity).
"""
from __future__ import annotations

from typing import Any


def step_embed_question(engine, text: str) -> list[float]:
    """Encode 1 câu text thành vector float normalized."""
    if engine.get_embedder() is None:
        raise RuntimeError("Embedder chưa được khởi tạo.")
    vec = engine.get_embedder().encode(
        [text],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0].tolist()
    return vec


def step_embed_batch(engine, texts: list[str]) -> list[list[float]]:
    """Encode nhiều text cùng lúc (dùng cho re-ranking hoặc multi-query)."""
    if engine.get_embedder() is None:
        raise RuntimeError("Embedder chưa được khởi tạo.")
    return engine.get_embedder().encode(
        texts,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    ).tolist()


def build_embedding_text(cleaned: dict[str, Any]) -> str:
    """Text dùng chung cho B3 encode và B5 request.retrieval_query.

    Ưu tiên `resolved_query` (câu đã resolve đại từ tham chiếu từ history)
    vì nó độc lập → embed khớp context tốt hơn câu gốc chứa đại từ.
    """
    base = (
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or cleaned.get("original")
        or ""
    )
    terms = cleaned.get("key_legal_terms") or []
    if terms:
        # Kết hợp query + top terms để vector có tín hiệu mạnh hơn
        enriched = f"{base}\nThuật ngữ: {' '.join(terms[:5])}"
    else:
        enriched = base
    return enriched


def step_embed_cleaned_query(engine, cleaned: dict[str, Any]) -> list[float]:
    """Embed resolved query và key terms bằng cùng text B5 ghi nhận."""
    from app.rag.steps.scope import normalize_query_scope, resolve_scope
    understanding = cleaned.setdefault('query_understanding', normalize_query_scope(
        cleaned.get('resolved_query') or cleaned.get('original') or cleaned.get('cleaned_query') or ''))
    if understanding['document_references']:
        # B2 normalizes citations; B3 resolves exact existing graph IDs before
        # B4 applies the same scope to both retrieval channels. No ID templates.
        cleaned['_graph_resolved_scope'] = resolve_scope(engine, understanding)
    return step_embed_question(engine, build_embedding_text(cleaned))
