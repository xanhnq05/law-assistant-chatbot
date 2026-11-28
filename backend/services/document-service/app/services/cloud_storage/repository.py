"""DocumentRepository — Cloud Storage repository cho document + relationships.

Responsibility:
    - Đọc/ghi structured JSON lên Cloud Storage (qua CloudStorage)
    - Quản lý relationships in+out cho 1 law
    - Auto-versioning khi update
    - KHÔNG quản lý Mongo (xem mongo_repository.py)
    - KHÔNG quản lý files PDF/DOCX gốc (xem original_file_repository.py)

USAGE:
    repo = DocumentRepository(CloudStorage("documents"))
    law = repo.load_law("D168-2024-ND-CP")
    rels = repo.load_relationships("D168-2024-ND-CP")
    repo.save_law("D168-2024-ND-CP", parsed_dict, snapshot=True)
    repo.delete_law_folder("D168-2024-ND-CP")  # cascade
"""
from __future__ import annotations

import json
import logging
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Optional
from app.services.relationship_contracts import relationship_identity, validate_storage_relationships

from app.services.cloud_storage.client import CloudStorage
from app.services.cloud_storage.exceptions import StorageBackendError, StorageConflictError, StorageNotFoundError
from app.services.cloud_storage.paths import (
    RELATIONSHIPS_JSON_NAME,
    list_paths_under_law,
    original_dir,
    structured_law_path,
    structured_relationships_path,
    validate_law_id,
    versions_dir,
)
from app.services.cloud_storage.versioning import (
    list_versions,
    snapshot_if_exists,
)

log = logging.getLogger("document-service.cloud_storage.repo")


# ============================================================
# Schema contracts
# ============================================================
class RelationshipRecord(dict):
    """1 relationship row.

    Schema:
        {
          "source": {"document_id": "...", "article_id": "...", "clause_id": "...", "point_id": "..."},
          "target": {"document_id": "...", "article_id": "...", "clause_id": "...", "point_id": "..."},
          "type": "AMENDS" | "ADDS" | "REPLACES" | "REPEALS",
          "description": "...",
          "confidence": 0.0-1.0,
          "detected_at": "2026-09-27T13:45:00Z"
        }
    """
    pass


RELATIONSHIP_TYPES = {"AMENDS", "ADDS", "REPLACES", "REPEALS"}


# ============================================================
# Repository
# ============================================================
class DocumentRepository:
    """CRUD operations cho 1 law trên Cloud Storage.

    Quản lý:
        - structured/law.json
        - structured/relationships.json
    KHÔNG quản lý:
        - original/*  (PDF/DOCX gốc — dùng OriginalFileRepository)
        - versions/*  (auto-handled bởi snapshot_if_exists)
    """

    def __init__(self, cs: CloudStorage) -> None:
        self._cs = cs

    # ------------------------------------------------------------
    # law.json
    # ------------------------------------------------------------
    def load_law(self, law_id: str) -> dict[str, Any]:
        """Load structured/law.json. Raise StorageNotFoundError nếu không có."""
        validate_law_id(law_id)
        return self._cs.download_json(structured_law_path(law_id))

    def law_exists(self, law_id: str) -> bool:
        validate_law_id(law_id)
        return self._cs.exists(structured_law_path(law_id))

    def save_law(
        self,
        law_id: str,
        law_dict: dict[str, Any],
        *,
        snapshot: bool = True,
    ) -> str:
        """Publish a first revision, or acknowledge an exact retry.

        The snapshot argument is kept for existing callers. Standard Storage
        cannot replace an expected revision atomically, even with a backup.
        """
        path = structured_law_path(law_id)
        payload = json.dumps(law_dict, ensure_ascii=False, indent=2).encode("utf-8")
        try:
            current = self._cs.download_bytes(path)
        except StorageNotFoundError:
            self._cs.upload_bytes(path, payload, content_type="application/json; charset=utf-8", upsert=False)
            if self._cs.download_bytes(path) != payload:
                raise StorageBackendError("CURRENT_WRITE_UNVERIFIED")
            return ""

        if current != payload:
            raise StorageConflictError("CURRENT_REPLACEMENT_BLOCKED: conditional write unavailable")
        return ""

    # ------------------------------------------------------------
    # relationships.json
    # ------------------------------------------------------------
    def load_relationships(self, law_id: str) -> dict[str, Any]:
        """Load structured/relationships.json.

        Returns:
            Dict dạng:
                {
                  "law_id": "D168-2024-ND-CP",
                  "updated_at": "2026-09-27T13:45:00Z",
                  "incoming":  [...],  # relationships mà văn bản khác trỏ vào law_id này
                  "outgoing":  [...]   # relationships mà law_id này trỏ đi văn bản khác
                }

            Nếu file không tồn tại → trả default empty (KHÔNG raise).
        """
        validate_law_id(law_id)
        try:
            return self._cs.download_json(structured_relationships_path(law_id))
        except StorageNotFoundError:
            log.debug("relationships.json not found for %s — returning empty", law_id)
            return self._empty_relationships(law_id)

    def relationships_exist(self, law_id: str) -> bool:
        validate_law_id(law_id)
        return self._cs.exists(structured_relationships_path(law_id))

    def save_relationships(
        self,
        law_id: str,
        relationships_doc: dict[str, Any],
        *,
        snapshot: bool = True,
    ) -> str:
        """Save structured/relationships.json. Auto-snapshot nếu tồn tại.

        Caller chịu trách nhiệm về format (incoming/outgoing arrays).
        Hàm này sẽ:
            1. Validate incoming/outgoing arrays
            2. Inject updated_at
            3. Snapshot (nếu snapshot=True)
            4. Upload
        """
        validate_law_id(law_id)
        # Validate structure
        if not isinstance(relationships_doc, dict):
            raise ValueError("relationships_doc phải là dict")
        for key in ("incoming", "outgoing"):
            if key not in relationships_doc:
                relationships_doc[key] = []
            elif not isinstance(relationships_doc[key], list):
                raise ValueError(f"relationships_doc.{key} phải là list")
        validate_storage_relationships(relationships_doc, law_id)
        # Inject metadata
        relationships_doc["law_id"] = law_id
        relationships_doc["updated_at"] = datetime.now(timezone.utc).isoformat()

        # Snapshot
        version_label = ""
        if snapshot:
            version_label = snapshot_if_exists(
                cs=self._cs,
                law_id=law_id,
                filenames=[RELATIONSHIPS_JSON_NAME],
            ) or ""

        self._cs.upload_json(
            structured_relationships_path(law_id),
            relationships_doc,
            content_type="application/json; charset=utf-8",
        )
        log.info("Saved relationships.json for %s (snapshot=%s)", law_id, version_label or "none")
        return version_label

    def upsert_relationship(
        self,
        law_id: str,
        *,
        direction: str,  # "incoming" | "outgoing"
        relationship: RelationshipRecord,
    ) -> None:
        """Add or update 1 relationship entry (matched by source/target/type).

        NOTE: KHÔNG snapshot (đây là granular update, không phải full overwrite).
        Nếu caller muốn snapshot mỗi lần upsert → gọi save_relationships(...) thay thế.
        """
        if direction not in ("incoming", "outgoing"):
            raise ValueError(f"direction phải là 'incoming' hoặc 'outgoing', got: {direction!r}")
        self._validate_relationship(relationship)

        doc = self.load_relationships(law_id)
        target_list = doc[direction]

        # Dedup: existing có cùng (source, target, type) → replace
        existing_idx = None
        for i, existing in enumerate(target_list):
            if (
                existing.get("source") == relationship.get("source")
                and existing.get("target") == relationship.get("target")
                and existing.get("type") == relationship.get("type")
            ):
                existing_idx = i
                break

        if existing_idx is not None:
            target_list[existing_idx] = dict(relationship)
        else:
            target_list.append(dict(relationship))

        self.save_relationships(law_id, doc, snapshot=False)

    def remove_relationship(
        self,
        law_id: str,
        *,
        direction: str,
        source_doc: str,
        target_doc: str,
        rel_type: str,
    ) -> bool:
        """Remove 1 relationship entry. Returns True nếu xoá được, False nếu không tìm thấy."""
        if direction not in ("incoming", "outgoing"):
            raise ValueError(f"direction phải là 'incoming' hoặc 'outgoing', got: {direction!r}")
        doc = self.load_relationships(law_id)
        target_list = doc.get(direction, [])

        before = len(target_list)
        doc[direction] = [
            r for r in target_list
            if not (
                r.get("source", {}).get("document_id") == source_doc
                and r.get("target", {}).get("document_id") == target_doc
                and r.get("type") == rel_type
            )
        ]
        if len(doc[direction]) == before:
            return False

        self.save_relationships(law_id, doc, snapshot=False)
        return True

    def merge_relationships_for_law(
        self,
        law_id: str,
        *,
        outgoing: Optional[list[RelationshipRecord]] = None,
    ) -> None:
        """Merge by provision identity, preserving legacy data and orientation.

        Preflight every document before saving. Sequential cloud writes are not
        atomic: failed saves must be reported/retried by the caller.
        """
        validate_law_id(law_id)
        outgoing_rels = outgoing or []
        for r in outgoing_rels:
            self._validate_relationship(r)
            if r["source"]["document_id"] != law_id or r["target"]["document_id"] == law_id:
                raise ValueError("RELATIONSHIP_SOURCE_TARGET_MISMATCH")
            validate_law_id(r["target"]["document_id"])
        if not outgoing_rels:
            return
        law_ids = [law_id, *sorted({r["target"]["document_id"] for r in outgoing_rels})]
        documents = {key: deepcopy(self.load_relationships(key)) for key in law_ids}
        for key, doc in documents.items():
            validate_storage_relationships(doc, key)

        def append_unique(items, incoming):
            keys = {relationship_identity(r) for r in items}
            for record in incoming:
                identity = relationship_identity(record)
                if identity not in keys:
                    items.append(deepcopy(record))
                    keys.add(identity)

        append_unique(documents[law_id]["outgoing"], outgoing_rels)
        for target_law in law_ids[1:]:
            mirrored = []
            for r in outgoing_rels:
                if r["target"]["document_id"] == target_law:
                    swapped = deepcopy(r)
                    swapped["source"], swapped["target"] = swapped["target"], swapped["source"]
                    mirrored.append(swapped)
            append_unique(documents[target_law]["incoming"], mirrored)
        for key in law_ids:
            validate_storage_relationships(documents[key], key)
        for key in law_ids:
            self.save_relationships(key, documents[key], snapshot=False)

    # ------------------------------------------------------------
    # Cascade delete
    # ------------------------------------------------------------
    def delete_law_folder(self, law_id: str) -> dict[str, Any]:
        """Xoá TOÀN BỘ folder {law_id}/ trên Cloud Storage.

        Bao gồm:
            - original/* (PDF/DOCX gốc)
            - structured/* (law.json, relationships.json)
            - versions/* (history)

        Returns:
            Dict {'deleted': int, 'prefixes': int} — số paths đã xoá.
        """
        validate_law_id(law_id)
        prefixes = list_paths_under_law(law_id)
        keys = [key for prefix in prefixes for key in self._cs.list_object_keys(prefix)]
        for start in range(0, len(keys), 100):
            self._cs.delete(keys[start:start + 100])
        if any(self._cs.list_object_keys(prefix) for prefix in prefixes):
            raise RuntimeError(f"Storage objects remain under {law_id} after cascade")
        return {"deleted": len(keys), "paths": keys}


    # ------------------------------------------------------------
    # List / versions
    # ------------------------------------------------------------
    def list_versions(self, law_id: str) -> list[dict]:
        """Proxy tới versioning.list_versions."""
        return list_versions(self._cs, law_id)

    # ------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------
    @staticmethod
    def _empty_relationships(law_id: str) -> dict[str, Any]:
        return {
            "law_id": law_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "incoming": [],
            "outgoing": [],
        }

    @staticmethod
    def _validate_relationship(r: Any) -> None:
        if not isinstance(r, dict):
            raise ValueError("relationship phải là dict")
        if r.get("type") not in RELATIONSHIP_TYPES:
            raise ValueError(f"relationship.type phải là 1 trong {RELATIONSHIP_TYPES}, got: {r.get('type')!r}")
        for endpoint in ("source", "target"):
            if endpoint not in r:
                raise ValueError(f"relationship.{endpoint} là required")
            ep = r[endpoint]
            if not isinstance(ep, dict):
                raise ValueError(f"relationship.{endpoint} phải là dict")
            if not ep.get("document_id"):
                raise ValueError(f"relationship.{endpoint}.document_id là required")
        relationship_identity(r)
