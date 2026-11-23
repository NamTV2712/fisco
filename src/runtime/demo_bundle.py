"""Build, validate, activate and roll back label-free PG/Cisco demo bundles."""

from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import uuid4

from src.retrieval.canonical_json import sha256_file


ACTIVE_POINTER_SCHEMA = "filingscope-demo-active-v1"
DEMO_RUNTIME_SCHEMA = "filingscope-demo-runtime-v1"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POINTER = Path(".local/filingscope/active.json")
DEFAULT_GENERATIONS = Path(".local/filingscope/generations")
_GENERATION_ID = re.compile(r"pgcisco-(?:[0-9a-f]{16}|[0-9a-f]{8}-[0-9a-f]{16})")
_QA_PATHS = (
    "questions.jsonl", "labels.jsonl", "judgments.jsonl", "gold.jsonl",
    "scoring", "review", "private", "pageindex", "acceptance-freeze.json", "acceptance-prefreeze.json",
)
_QA_FILE_PREFIXES = ("prediction-", "predictions-", "score-", "scores-")
_RUNTIME_FILES = ("corpus.json", "filing-inventory.json", "pages.jsonl")
_RUNTIME_DIRECTORIES = ("filings", "index", "sec")

EXPECTED_DEMO_FILINGS: dict[str, dict[str, Any]] = {
    "PG_FY2026_10K": {
        "document_id": "PG_FY2026_10K",
        "cik": 80424,
        "accession": "0000080424-26-000103",
        "document_sha256": "sha256:74b15a515861f0ce04b51950ab33a6e046bdad8c8abbcfa3ea18435ca198aa3c",
        "filed": "2026-08-04",
        "form": "10-K",
        "source_url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm",
        "ticker": "PG",
        "company": "The Procter & Gamble Company",
        "pdf_accession": "0001193125-26-372220",
    },
    "CSCO_FY2026_10K": {
        "document_id": "CSCO_FY2026_10K",
        "cik": 858877,
        "accession": "0000858877-26-000132",
        "document_sha256": "sha256:d66831e14c6d15663df5ed9c140a28c64561a1800fdff1f8f89f3430919e9531",
        "filed": "2026-09-02",
        "form": "10-K",
        "source_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm",
        "ticker": "CSCO",
        "company": "Cisco Systems, Inc.",
        "pdf_accession": "0001308179-26-000441",
    },
}


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def _corpus(bundle: Path) -> dict[str, Any]:
    corpus = _read_json(bundle / "corpus.json")
    rows = corpus.get("filings")
    if not isinstance(rows, list):
        raise ValueError("Demo corpus must include a filing inventory")
    observed: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("document_id"), str):
            raise ValueError("Demo corpus contains a malformed filing")
        document_id = row["document_id"]
        expected = EXPECTED_DEMO_FILINGS.get(document_id)
        if expected is None or document_id in observed:
            raise ValueError("Demo corpus must contain only the pinned PG/Cisco filings")
        for key in ("cik", "accession", "document_sha256", "filed", "form", "source_url"):
            if row.get(key) != expected[key]:
                raise ValueError(f"Pinned filing identity mismatch for {document_id}: {key}")
        observed[document_id] = row
    if set(observed) != set(EXPECTED_DEMO_FILINGS):
        raise ValueError("Demo corpus must contain exactly PG and Cisco FY2026")
    fingerprint = str(corpus.get("fingerprint", "")).removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError("Demo corpus has no valid immutable fingerprint")
    return corpus


def demo_generation_id(corpus: dict[str, Any]) -> str:
    fingerprint = str(corpus.get("fingerprint", "")).removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError("Demo corpus has no valid immutable fingerprint")
    return f"pgcisco-{fingerprint[:16]}"


def demo_payload_sha256(bundle: Path) -> str:
    """Fingerprint the exact allowlisted runtime files copied into a generation."""
    bundle = bundle.resolve()
    entries: list[tuple[str, str]] = []
    for name in _RUNTIME_FILES:
        path = bundle / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Demo runtime input is missing or unsafe: {name}")
        entries.append((name, sha256_file(path)))
    for name in _RUNTIME_DIRECTORIES:
        root = bundle / name
        if not root.is_dir() or root.is_symlink():
            raise ValueError(f"Demo runtime directory is missing or unsafe: {name}")
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Demo runtime contains an unsafe symbolic link: {path.relative_to(bundle)}")
            if path.is_file():
                entries.append((path.relative_to(bundle).as_posix(), sha256_file(path)))
    manifest = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(manifest).hexdigest()}"


def _versioned_demo_generation_id(corpus: dict[str, Any], payload_sha256: str) -> str:
    fingerprint = str(corpus.get("fingerprint", "")).removeprefix("sha256:")
    payload = payload_sha256.removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint) or not re.fullmatch(r"[0-9a-f]{64}", payload):
        raise ValueError("Demo generation requires valid corpus and runtime payload fingerprints")
    return f"pgcisco-{fingerprint[:8]}-{payload[:16]}"


def _validate_inventory(bundle: Path) -> None:
    rows = json.loads((bundle / "filing-inventory.json").read_bytes())
    if not isinstance(rows, list) or len(rows) != len(EXPECTED_DEMO_FILINGS):
        raise ValueError("Demo inventory must contain exactly two pinned filings")
    observed: dict[str, dict[str, Any]] = {}
    for row in rows:
        document_id = row.get("document_id") if isinstance(row, dict) else None
        expected = EXPECTED_DEMO_FILINGS.get(document_id)
        if expected is None or document_id in observed:
            raise ValueError("Demo inventory contains an unsupported or duplicate filing")
        for key in ("cik", "accession", "document_sha256", "filed", "form", "source_url", "ticker", "company"):
            if row.get(key) != expected[key]:
                raise ValueError(f"Pinned filing inventory mismatch for {document_id}: {key}")
        observed[document_id] = row
    if set(observed) != set(EXPECTED_DEMO_FILINGS):
        raise ValueError("Demo inventory must contain exactly PG and Cisco FY2026")


def _validate_source_files(bundle: Path) -> None:
    actual_pdfs = {path.name for path in (bundle / "filings").glob("*.pdf")}
    expected_pdfs = {f"{document_id}.pdf" for document_id in EXPECTED_DEMO_FILINGS}
    if actual_pdfs != expected_pdfs:
        raise ValueError("Demo source directory must contain only the pinned PG/Cisco PDFs")
    sec_manifest = _read_json(bundle / "sec" / "manifest.json")
    issuers = sec_manifest.get("issuers")
    if not isinstance(issuers, dict) or set(issuers) != {"PG", "CSCO"}:
        raise ValueError("Demo SEC snapshot must contain only PG and Cisco")
    expected_ciks = {"PG": 80424, "CSCO": 858877}
    if any(int(issuers[ticker].get("cik", -1)) != cik for ticker, cik in expected_ciks.items()):
        raise ValueError("Demo SEC snapshot issuer identity mismatch")


def _validate_no_qa_material(bundle: Path) -> None:
    for path in bundle.rglob("*"):
        relative = path.relative_to(bundle)
        for component in relative.parts:
            name = component.casefold()
            if name in _QA_PATHS or name.startswith(_QA_FILE_PREFIXES):
                raise ValueError(f"Demo runtime must not contain QA or PageIndex material: {relative}")


def validate_demo_source_bundle(bundle: Path) -> dict[str, Any]:
    """Validate PG/Cisco source identity; QA inputs may exist in this source bundle."""
    bundle = bundle.resolve()
    corpus = _corpus(bundle)
    _validate_inventory(bundle)
    _validate_source_files(bundle)
    return corpus


def validate_demo_runtime_bundle(bundle: Path, *, expected_generation_id: str | None = None) -> dict[str, Any]:
    """Validate a demo payload and reject QA material and all other issuers."""
    bundle = bundle.resolve()
    corpus = _corpus(bundle)
    _validate_inventory(bundle)
    _validate_source_files(bundle)
    _validate_no_qa_material(bundle)
    runtime = _read_json(bundle / "runtime-inputs.json")
    generation_id = expected_generation_id or bundle.name
    payload_sha256 = demo_payload_sha256(bundle)
    recorded_payload_sha256 = runtime.get("runtime_payload_sha256")
    if recorded_payload_sha256 is not None and recorded_payload_sha256 != payload_sha256:
        raise ValueError("Demo runtime payload hash differs from its receipt")
    expected_id = (
        _versioned_demo_generation_id(corpus, payload_sha256)
        if recorded_payload_sha256 is not None
        else demo_generation_id(corpus)
    )
    if (runtime.get("schema") != DEMO_RUNTIME_SCHEMA
            or runtime.get("cohort") != "pg-cisco-demo"
            or runtime.get("generation_id") != generation_id
            or runtime.get("document_ids") != sorted(EXPECTED_DEMO_FILINGS)
            or runtime.get("qa_questions_included") is not False
            or runtime.get("qa_labels_included") is not False
            or runtime.get("corpus_sha256") != sha256_file(bundle / "corpus.json")):
        raise ValueError("Demo runtime receipt does not match the pinned label-free PG/Cisco corpus")
    if generation_id != expected_id:
        raise ValueError("Demo generation ID does not match its corpus and runtime payload")
    return runtime


def validate_demo_runtime_bundle_full(bundle: Path) -> None:
    """Load every pinned runtime artifact before allowing a generation promotion."""
    bundle = bundle.resolve()
    validate_demo_runtime_bundle(bundle)
    from src.runtime.filing_bundle import load_filing_runtime

    runtime = load_filing_runtime(bundle, retrieval_policy="statement")
    loaded = {filing.document_id: filing for filing in runtime.corpus.filings}
    if set(loaded) != set(EXPECTED_DEMO_FILINGS):
        raise ValueError("Loaded demo runtime contains an unsupported filing")
    for document_id, expected in EXPECTED_DEMO_FILINGS.items():
        filing = loaded[document_id]
        if (filing.cik != expected["cik"] or filing.accession != expected["accession"]
                or filing.document_sha256 != expected["document_sha256"]):
            raise ValueError(f"Loaded demo filing identity mismatch for {document_id}")


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


@contextmanager
def _publisher_lock(path: Path) -> Iterator[None]:
    """Serialize promotions and rollbacks across processes on Windows and POSIX."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class ActiveDemoBundle:
    """Manage an immutable generation directory and atomic active pointer."""

    def __init__(
        self,
        project_root: Path = PROJECT_ROOT,
        *,
        pointer_path: Path = DEFAULT_POINTER,
        generations_root: Path = DEFAULT_GENERATIONS,
    ) -> None:
        self.project_root = project_root.resolve()
        self.pointer_path = self._under_root(pointer_path)
        self.generations_root = self._under_root(generations_root)
        if self.pointer_path.drive.casefold() != self.generations_root.drive.casefold():
            raise ValueError("Active pointer and generations must be on the same volume")
        self.lock_path = self.pointer_path.with_name(f"{self.pointer_path.name}.lock")

    def _under_root(self, path: Path) -> Path:
        path = path if path.is_absolute() else self.project_root / path
        resolved = path.resolve()
        try:
            resolved.relative_to(self.project_root)
        except ValueError as error:
            raise ValueError("Demo pointer and generation paths must stay within the project root") from error
        return resolved

    def _read_state(self) -> dict[str, Any]:
        if not self.pointer_path.exists():
            return {"schema": ACTIVE_POINTER_SCHEMA, "current": None, "previous": None}
        state = _read_json(self.pointer_path)
        if state.get("schema") != ACTIVE_POINTER_SCHEMA or set(state) != {"schema", "current", "previous"}:
            raise ValueError("Active demo pointer has an unsupported schema")
        for slot in ("current", "previous"):
            record = state[slot]
            if record is not None:
                self._validate_record_shape(record)
        return state

    @staticmethod
    def _validate_record_shape(record: Any) -> dict[str, str]:
        if (not isinstance(record, dict)
                or set(record) != {"generation_id", "corpus_sha256", "runtime_inputs_sha256"}
                or not isinstance(record.get("generation_id"), str)
                or _GENERATION_ID.fullmatch(record["generation_id"]) is None
                or not isinstance(record.get("corpus_sha256"), str)
                or not record["corpus_sha256"].startswith("sha256:")
                or not isinstance(record.get("runtime_inputs_sha256"), str)
                or not record["runtime_inputs_sha256"].startswith("sha256:")):
            raise ValueError("Active demo pointer contains a malformed generation record")
        return record

    def _bundle_path(self, record: dict[str, str]) -> Path:
        record = self._validate_record_shape(record)
        bundle = (self.generations_root / record["generation_id"]).resolve()
        try:
            bundle.relative_to(self.generations_root)
        except ValueError as error:
            raise ValueError("Active generation path escapes the generation directory") from error
        if bundle.parent != self.generations_root or not bundle.is_dir():
            raise ValueError("Active demo generation is missing or outside the generation directory")
        if sha256_file(bundle / "corpus.json") != record["corpus_sha256"]:
            raise ValueError("Active demo corpus hash differs from the pointer")
        if sha256_file(bundle / "runtime-inputs.json") != record["runtime_inputs_sha256"]:
            raise ValueError("Active demo runtime receipt hash differs from the pointer")
        validate_demo_runtime_bundle(bundle, expected_generation_id=record["generation_id"])
        return bundle

    def _record(self, bundle: Path) -> dict[str, str]:
        bundle = bundle.resolve()
        if bundle.parent != self.generations_root:
            raise ValueError("Only immutable generation directories can be activated")
        runtime = validate_demo_runtime_bundle(bundle)
        return {
            "generation_id": runtime["generation_id"],
            "corpus_sha256": runtime["corpus_sha256"],
            "runtime_inputs_sha256": sha256_file(bundle / "runtime-inputs.json"),
        }

    def resolve_current_bundle(self) -> Path:
        """Resolve and verify the current pointer once during process startup."""
        state = self._read_state()
        current = state.get("current")
        if current is None:
            raise ValueError("No active demo bundle is published")
        return self._bundle_path(current)

    def status(self) -> dict[str, Any]:
        """Return a pointer snapshot after verifying any referenced generations."""
        state = self._read_state()
        for slot in ("current", "previous"):
            if state[slot] is not None:
                self._bundle_path(state[slot])
        return state

    def promote(
        self,
        bundle: Path,
        *,
        validator: Callable[[Path], None] = validate_demo_runtime_bundle_full,
    ) -> dict[str, Any]:
        """Validate a candidate, then atomically publish it and retain the old generation."""
        bundle = bundle.resolve()
        record = self._record(bundle)
        validator(bundle)
        with _publisher_lock(self.lock_path):
            state = self._read_state()
            previous = state.get("current")
            if previous is not None:
                previous_bundle = self._bundle_path(previous)
                if previous["generation_id"] == record["generation_id"]:
                    return state
                if previous_bundle == bundle:
                    raise ValueError("An active generation path cannot be republished under another identity")
            updated = {"schema": ACTIVE_POINTER_SCHEMA, "current": record, "previous": previous}
            _atomic_write_json(self.pointer_path, updated)
            return updated

    def rollback(
        self,
        *,
        validator: Callable[[Path], None] = validate_demo_runtime_bundle_full,
    ) -> dict[str, Any]:
        """Validate the previous generation and atomically make it current."""
        with _publisher_lock(self.lock_path):
            state = self._read_state()
            current = state.get("current")
            previous = state.get("previous")
            if current is None or previous is None:
                raise ValueError("No previous verified demo generation is available")
            previous_bundle = self._bundle_path(previous)
            validator(previous_bundle)
            try:
                self._bundle_path(current)
                retained_current = current
            except (OSError, ValueError):
                retained_current = None
            updated = {"schema": ACTIVE_POINTER_SCHEMA, "current": previous, "previous": retained_current}
            _atomic_write_json(self.pointer_path, updated)
            return updated


def prepare_and_promote_demo_bundle(
    source_bundle: Path,
    active: ActiveDemoBundle,
    *,
    validator: Callable[[Path], None] = validate_demo_runtime_bundle_full,
) -> Path:
    """Copy only runtime files into a new PG/Cisco generation and promote it."""
    source_bundle = source_bundle.resolve()
    corpus = validate_demo_source_bundle(source_bundle)
    source_payload_sha256 = demo_payload_sha256(source_bundle)
    generation_id = _versioned_demo_generation_id(corpus, source_payload_sha256)
    active.generations_root.mkdir(parents=True, exist_ok=True)
    target = active.generations_root / generation_id
    source_corpus_sha256 = sha256_file(source_bundle / "corpus.json")

    if target.exists():
        existing = validate_demo_runtime_bundle(target, expected_generation_id=generation_id)
        if (existing.get("source_corpus_sha256") != source_corpus_sha256
                or existing.get("runtime_payload_sha256") != source_payload_sha256):
            raise ValueError("Existing generation does not match the source payload; use a new generation ID")
        active.promote(target, validator=validator)
        return target

    staging = active.generations_root / f".staging-{uuid4().hex}"
    staging.mkdir(parents=False, exist_ok=False)
    try:
        for name in _RUNTIME_FILES:
            shutil.copyfile(source_bundle / name, staging / name)
        for name in _RUNTIME_DIRECTORIES:
            shutil.copytree(source_bundle / name, staging / name)
        if demo_payload_sha256(staging) != source_payload_sha256:
            raise ValueError("Runtime source changed while the demo generation was being built")
        runtime_inputs = {
            "schema": DEMO_RUNTIME_SCHEMA,
            "cohort": "pg-cisco-demo",
            "generation_id": generation_id,
            "document_ids": sorted(EXPECTED_DEMO_FILINGS),
            "corpus_sha256": source_corpus_sha256,
            "source_corpus_sha256": source_corpus_sha256,
            "runtime_payload_sha256": source_payload_sha256,
            "qa_questions_included": False,
            "qa_labels_included": False,
        }
        (staging / "runtime-inputs.json").write_text(
            json.dumps(runtime_inputs, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        validate_demo_runtime_bundle(staging, expected_generation_id=generation_id)
        try:
            os.replace(staging, target)
        except OSError:
            if not target.is_dir():
                raise
            # A concurrent builder may have published the identical immutable generation.
            existing = validate_demo_runtime_bundle(target, expected_generation_id=generation_id)
            if (existing.get("source_corpus_sha256") != source_corpus_sha256
                    or existing.get("runtime_payload_sha256") != source_payload_sha256):
                raise ValueError("Concurrent generation publication produced different content")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    active.promote(target, validator=validator)
    return target
