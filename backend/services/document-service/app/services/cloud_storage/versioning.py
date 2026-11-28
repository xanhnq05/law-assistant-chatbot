"""Create and read immutable recovery snapshots for structured documents."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.services.cloud_storage.client import CloudStorage
from app.services.cloud_storage.exceptions import StorageBackendError, StorageNotFoundError
from app.services.cloud_storage.paths import (
    LAW_JSON_NAME,
    RELATIONSHIPS_JSON_NAME,
    make_version_label,
    structured_law_path,
    structured_relationships_path,
    validate_law_id,
    version_path,
    versions_dir,
)

def snapshot_if_exists(
    *,
    cs: CloudStorage,
    law_id: str,
    filenames: list[str],
    version_label: Optional[str] = None,
    at: Optional[datetime] = None,
) -> Optional[str]:
    """Copy exact current bytes to create-only keys and verify every copy."""
    validate_law_id(law_id)
    sources = {
        LAW_JSON_NAME: structured_law_path(law_id),
        RELATIONSHIPS_JSON_NAME: structured_relationships_path(law_id),
    }
    copies = {}
    for name in filenames:
        if name not in sources:
            raise ValueError(f"Unsupported snapshot filename: {name}")
        try:
            copies[name] = cs.download_bytes(sources[name])
        except StorageNotFoundError:
            continue
    if not copies:
        return None

    if len(copies) != len(set(filenames)):
        raise StorageBackendError("SNAPSHOT_SOURCE_SET_INCOMPLETE")

    if version_label is None:
        versions = list_versions(cs, law_id)
        numbers = (item["label"].split("-", 1)[0].removeprefix("v") for item in versions)
        number = max((int(n) for n in numbers if n.isdecimal()), default=0) + 1
        version_label = make_version_label(number, at=at or datetime.now(timezone.utc))

    for name, data in copies.items():
        target = version_path(law_id, version_label, name)
        cs.upload_bytes(target, data, content_type="application/json; charset=utf-8", upsert=False)
        if cs.download_bytes(target) != data:
            raise StorageBackendError(f"SNAPSHOT_VERIFICATION_FAILED: {target}")
    return version_label


def list_versions(cs: CloudStorage, law_id: str) -> list[dict]:
    """List tất cả versions cho 1 law_id.

    Returns:
        List of {label, files: [...]}
        Sort by version number desc (mới nhất trước).
    """
    validate_law_id(law_id)
    paths = cs.list_object_keys(versions_dir(law_id).rstrip("/"))

    # Group by version label
    by_label: dict[str, list[str]] = {}
    for p in paths:
        parts = p.split("/")
        if len(parts) < 4:
            continue
        label = parts[2]
        filename = parts[3]
        by_label.setdefault(label, []).append(filename)

    # Sort by version number desc
    def _version_num(label: str) -> int:
        try:
            return int(label.split("-", 1)[0].lstrip("v"))
        except (ValueError, IndexError):
            return 0

    out = []
    for label in sorted(by_label.keys(), key=_version_num, reverse=True):
        out.append(
            {
                "label": label,
                "files": sorted(by_label[label]),
            }
        )
    return out


__all__ = [
    "snapshot_if_exists",
    "list_versions",
]
