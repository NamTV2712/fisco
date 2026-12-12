"""Backup a PostgreSQL pilot and its immutable filing evidence."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from psycopg.conninfo import conninfo_to_dict

from src.enterprise.postgres import PilotStore
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


def _pg(command: str, args: list[str], store: PilotStore) -> None:
    env = os.environ.copy()
    names = {"dbname": "PGDATABASE", "user": "PGUSER", "password": "PGPASSWORD", "application_name": "PGAPPNAME"}
    for key, value in conninfo_to_dict(store.dsn).items():
        env[names.get(key, "PG" + key.upper())] = value
    if command == "pg_restore":
        args = ["-d", env.get("PGDATABASE", "filingscope"), *args]
    subprocess.run([command, *args], env=env, check=True, timeout=600)


def _backup_files(cache: Path) -> list[Path]:
    return [
        path for folder, pattern in (("sha256", "*.blob"), ("sha256", "*.zip"), ("urls", "*.json"))
        for path in sorted((cache / folder).glob(pattern))
        if path.is_file() and not path.is_symlink()
    ]


def create_backup(store: PilotStore, root: Path, destination: Path) -> dict[str, Any]:
    if destination.exists():
        raise ValueError("Choose a new backup directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".filingscope-backup-", dir=destination.parent) as scratch:
        staged = Path(scratch) / "backup"
        staged.mkdir()
        dump = staged / "workspace.pg"
        _pg("pg_dump", ["--format=custom", "--exclude-table-data=pilot_sessions", "-f", str(dump)], store)
        inventory = {"workspace.pg": sha256_file(dump)}
        cache = root / "cache"
        for path in _backup_files(cache):
            name = (Path("cache") / path.relative_to(cache)).as_posix()
            target = staged / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            digest = sha256_file(target)
            if path.parent.name == "sha256" and digest[7:] != path.stem:
                raise ValueError(f"Content-addressed file failed validation: {name}")
            inventory[name] = digest
        vn = root / "vn-pilot"
        if vn.exists():
            from src.ingestion.vn_pdf_store import VnPilotCache

            view = VnPilotCache.public_view(vn)
            versions = []
            for version in view.versions:
                source = view.cached_pdf_path(version)
                if source is None:
                    continue
                digest = sha256_file(source)
                if version.content_sha256 != digest[7:] or source.is_symlink():
                    raise ValueError("Vietnam document hash mismatch")
                target = staged / "vn-pilot" / "raw" / (digest[7:] + ".pdf")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                if sha256_file(target) != digest:
                    raise ValueError("Vietnam document changed during backup")
                inventory[target.relative_to(staged).as_posix()] = digest
                versions.append({**version.to_dict(), "local_path": None})
            if versions:
                registry = staged / "vn-pilot" / "registry.json"
                registry.write_bytes(canonical_json_bytes({
                    "schema": "fisco-vn-registry-v1", "versions": versions,
                    "events": [event.to_dict() for event in view.events],
                }))
                inventory["vn-pilot/registry.json"] = sha256_file(registry)
        manifest = {"schema": "filingscope-pilot-backup-v1", "files": inventory}
        (staged / "manifest.json").write_bytes(canonical_json_bytes(manifest))
        staged.rename(destination)
    return manifest


def _referenced_evidence(brief: dict[str, Any]) -> set[str]:
    evidence = list(brief["grid"].get("sources") or [])
    for explanation in brief.get("management_explanations") or []:
        evidence.extend(explanation.get("drivers") or [])
        if explanation.get("primary_evidence"):
            evidence.append(explanation["primary_evidence"])
    hashes = {str(source.get("content_sha256") or "") for source in evidence}
    if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", digest) for digest in hashes):
        raise ValueError("An approved source is missing its immutable hash.")
    return hashes


def verify_restored_briefs(store: PilotStore, root: Path) -> dict[str, int]:
    with store.connection() as db:
        approved = db.execute(
            "SELECT workspace_id, brief_id FROM briefs WHERE approved_revision_id IS NOT NULL",
        ).fetchall()
    verified_hashes: set[str] = set()
    for row in approved:
        brief = store.brief(row["workspace_id"], row["brief_id"], viewer_only=True)
        if brief["active_revision"]["status"] != "APPROVED":
            raise ValueError("The approved revision could not be reopened.")
        for digest in _referenced_evidence(brief) - verified_hashes:
            blob = root / "cache" / "sha256" / (digest[7:] + ".blob")
            if not blob.is_file() or sha256_file(blob) != digest:
                raise ValueError("An approved filing blob is missing or corrupt.")
            verified_hashes.add(digest)
    return {"approved_briefs": len(approved), "verified_source_blobs": len(verified_hashes)}


def restore_backup(store: PilotStore, root: Path, backup: Path) -> dict[str, int]:
    manifest = json.loads((backup / "manifest.json").read_bytes())
    if manifest.get("schema") != "filingscope-pilot-backup-v1":
        raise ValueError("Unknown backup format.")
    files = manifest["files"]
    if "workspace.pg" not in files:
        raise ValueError("Backup is missing its PostgreSQL archive.")
    for name, digest in files.items():
        if name != "workspace.pg" and not re.fullmatch(
            r"cache/(?:sha256/[0-9a-f]{64}\.(?:blob|zip)|urls/[0-9a-f]{64}\.json)"
            r"|vn-pilot/(?:raw/[0-9a-f]{64}\.pdf|registry\.json)", name,
        ):
            raise ValueError("Unexpected backup path.")
        path = backup / name
        if path.is_symlink() or sha256_file(path) != digest:
            raise ValueError("A backup file failed its SHA-256 check.")
    with store.connection() as db:
        if db.execute("SELECT to_regclass('public.workspaces') AS existing").fetchone()["existing"]:
            raise ValueError("Restore to a fresh PostgreSQL database.")
    if root.exists() and any(root.iterdir()):
        raise ValueError("Restore to a fresh filing volume.")
    root.mkdir(parents=True, exist_ok=True)
    for name in files.keys() - {"workspace.pg"}:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup / name, target)
    _pg("pg_restore", ["--exit-on-error", "--single-transaction", "--no-owner", "--no-privileges",
                        str(backup / "workspace.pg")], store)
    return verify_restored_briefs(store, root)
