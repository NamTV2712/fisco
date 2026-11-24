"""Build and verify generation-bound FTS5 sidecars for the local PG/Cisco Research Lab."""

from __future__ import annotations

from pathlib import Path

from src.retrieval.sparse_fts5 import SparseFts5Index, build_sparse_sidecar
from src.runtime.demo_bundle import validate_demo_runtime_bundle
from src.runtime.filing_models import Corpus


DEFAULT_LAB_SIDECAR_ROOT = Path(".local/filingscope/lab-sidecars")


def lab_sidecar_dir(bundle: Path, sidecar_root: Path = DEFAULT_LAB_SIDECAR_ROOT) -> Path:
    resolved_bundle = bundle.resolve()
    runtime_receipt = validate_demo_runtime_bundle(resolved_bundle)
    generation_id = str(runtime_receipt["generation_id"])
    return (sidecar_root / generation_id).resolve()


def ensure_lab_sidecar(bundle: Path, sidecar_root: Path = DEFAULT_LAB_SIDECAR_ROOT) -> Path:
    """Return a verified FTS5 sidecar directory for the exact immutable PG/Cisco generation.

    Never writes inside the immutable generation directory so its payload hash
    remains untouched.
    """
    resolved_bundle = bundle.resolve()
    target_dir = lab_sidecar_dir(resolved_bundle, sidecar_root)
    corpus = Corpus.model_validate_json((resolved_bundle / "corpus.json").read_bytes())
    try:
        SparseFts5Index(
            target_dir,
            index_id=corpus.index_id,
            corpus_fingerprint_value=corpus.fingerprint,
            chunks_sha256=corpus.chunks_sha256,
            pages_sha256=corpus.pages_sha256,
        )
        return target_dir
    except (FileNotFoundError, OSError, ValueError):
        pass

    build_sparse_sidecar(
        resolved_bundle / "index",
        resolved_bundle / "pages.jsonl",
        target_dir,
    )
    SparseFts5Index(
        target_dir,
        index_id=corpus.index_id,
        corpus_fingerprint_value=corpus.fingerprint,
        chunks_sha256=corpus.chunks_sha256,
        pages_sha256=corpus.pages_sha256,
    )
    return target_dir
