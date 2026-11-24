"""M9 Content-addressed backup and fresh-host restore verification for enterprise workspace state + SEC source blobs."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.weekly_brief import WeeklyBriefStore


STATE_FILES = (
    "briefs.json",
    "watchlists.json",
    "alerts.json",
    "filing_events.json",
    "workspace_config.json",
    "jobs.sqlite",
)


def create_verified_backup(
    *,
    workspace_dir: Path,
    source_cache_dir: Path,
    backup_dir: Path,
) -> dict[str, Any]:
    """Snapshot workspace state + every referenced SourceCache blob/receipt with SHA-256 verification."""
    workspace_dir = Path(workspace_dir)
    source_cache_dir = Path(source_cache_dir)
    backup_dir = Path(backup_dir)
    state_out = backup_dir / "state"
    blobs_out = backup_dir / "cache" / "sha256"
    urls_out = backup_dir / "cache" / "urls"
    state_out.mkdir(parents=True, exist_ok=True)
    blobs_out.mkdir(parents=True, exist_ok=True)
    urls_out.mkdir(parents=True, exist_ok=True)

    files_manifest: list[dict[str, Any]] = []

    def _copy_hashed(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        files_manifest.append({
            "relpath": dst.relative_to(backup_dir).as_posix(),
            "sha256": sha256_file(dst),
            "size": dst.stat().st_size,
        })

    # 1. Copy all present workspace state files
    for fname in STATE_FILES:
        src = workspace_dir / fname
        if src.is_file():
            _copy_hashed(src, state_out / fname)

    # 2. Collect every content_sha256 referenced by briefs + alerts + filing events, plus all cache receipts
    referenced_hashes: set[str] = set()
    briefs_path = workspace_dir / "briefs.json"
    approved_brief_ids: list[str] = []
    if briefs_path.is_file():
        bdata = json.loads(briefs_path.read_text(encoding="utf-8"))
        for bid, b in bdata.get("briefs", {}).items():
            if b.get("approved_revision_id"):
                approved_brief_ids.append(bid)
            for s in (b.get("grid") or {}).get("sources") or []:
                h = s.get("content_sha256")
                if isinstance(h, str) and h.startswith("sha256:"):
                    referenced_hashes.add(h[7:])

    sha_dir = source_cache_dir / "sha256"
    if sha_dir.is_dir():
        for blob in sorted(sha_dir.iterdir()):
            if blob.is_file():
                # Include all blobs (both referenced by approved briefs and cached metadata)
                _copy_hashed(blob, blobs_out / blob.name)

    urls_dir = source_cache_dir / "urls"
    if urls_dir.is_dir():
        for rec in sorted(urls_dir.iterdir()):
            if rec.is_file():
                _copy_hashed(rec, urls_out / rec.name)

    manifest = {
        "schema": "filingscope-backup-manifest-v1",
        "created_at": datetime.now(UTC).isoformat(),
        "approved_brief_ids": sorted(approved_brief_ids),
        "referenced_blob_count": len(referenced_hashes),
        "file_count": len(files_manifest),
        "files": sorted(files_manifest, key=lambda x: x["relpath"]),
    }
    (backup_dir / "backup_manifest.json").write_bytes(canonical_json_bytes(manifest))
    return manifest


def restore_and_verify_backup(
    *,
    backup_dir: Path,
    target_workspace_dir: Path,
    target_cache_dir: Path,
) -> dict[str, Any]:
    """Restore a backup onto a fresh host directory, verify every SHA-256, and open every approved brief + citation."""
    backup_dir = Path(backup_dir)
    target_workspace_dir = Path(target_workspace_dir)
    target_cache_dir = Path(target_cache_dir)
    manifest_path = backup_dir / "backup_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1. Verify every backed-up file hash before writing anything to target host!
    for entry in manifest.get("files") or []:
        src = backup_dir / entry["relpath"]
        if not src.is_file() or sha256_file(src) != entry["sha256"]:
            raise ValueError(f"Backup integrity check failed for {entry['relpath']}")

    # 2. Restore state files and content-addressed cache onto fresh target directories
    target_workspace_dir.mkdir(parents=True, exist_ok=True)
    target_cache_dir.mkdir(parents=True, exist_ok=True)
    for entry in manifest.get("files") or []:
        rel = str(entry["relpath"])
        src = backup_dir / rel
        if rel.startswith("state/"):
            dst = target_workspace_dir / rel.removeprefix("state/")
        elif rel.startswith("cache/"):
            dst = target_cache_dir / rel.removeprefix("cache/")
        else:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if sha256_file(dst) != entry["sha256"]:
            raise ValueError(f"Restored file hash mismatch for {rel}")

    # 3. Open every approved brief from the restored host and verify every cited source blob exists & hashes cleanly!
    restored_briefs: list[dict[str, Any]] = []
    bstore = WeeklyBriefStore(target_workspace_dir)
    for bid in manifest.get("approved_brief_ids") or []:
        brief = bstore.get_brief(bid, viewer_only=True)
        verified_citations = 0
        for src_item in (brief.get("grid") or {}).get("sources") or []:
            h = src_item.get("content_sha256")
            if isinstance(h, str) and h.startswith("sha256:"):
                blob = target_cache_dir / "sha256" / f"{h[7:]}.blob"
                if not blob.is_file() or sha256_file(blob) != h:
                    raise ValueError(f"Cited source blob missing/corrupt after restore: {h}")
                verified_citations += 1
        restored_briefs.append({
            "brief_id": bid,
            "approved_revision_id": brief["approved_revision_id"],
            "evidence_fingerprint": brief["active_revision"]["evidence_fingerprint"],
            "verified_citations": verified_citations,
        })

    return {
        "schema": "filingscope-restore-verification-v1",
        "restored_at": datetime.now(UTC).isoformat(),
        "files_verified": len(manifest.get("files") or []),
        "approved_briefs_restored": len(restored_briefs),
        "restored_briefs": restored_briefs,
        "all_checks_passed": True,
    }
