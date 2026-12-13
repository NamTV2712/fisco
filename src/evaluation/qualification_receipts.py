"""Byte-locked predictions and a label-free question boundary for qualification."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class QualificationQuestion(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    suite: Literal["financebench_dev60", "financebench_validation45", "sec_dev24", "finrank_130", "dry_run"]
    question: str = Field(min_length=1)
    issuer: str = Field(min_length=1)
    document: str | None = None
    pinned_document: str | None = None


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _jsonl(rows: Iterable[Mapping[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
        for row in rows
    )


def write_once(path: Path, payload: bytes) -> str:
    """Atomically publish complete bytes, permitting an identical resume."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.part")
    try:
        with tmp.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except PermissionError:
            if os.name != "nt":
                raise
            try:
                os.rename(tmp, path)
            except FileExistsError:
                if path.read_bytes() != payload:
                    raise ValueError(f"immutable artifact {path.name} differs")
        except FileExistsError:
            if path.read_bytes() != payload:
                raise ValueError(f"immutable artifact {path.name} differs")
    finally:
        tmp.unlink(missing_ok=True)
    return sha256_bytes(payload)


def write_rows(path: Path, rows: Iterable[Mapping[str, Any]]) -> str:
    return write_once(path, _jsonl(rows))


def question_inputs(path: Path, *, digest: str | None = None) -> tuple[QualificationQuestion, ...]:
    payload = path.read_bytes()
    if digest is not None and sha256_bytes(payload) != digest:
        raise ValueError("question input digest mismatch")
    rows = tuple(QualificationQuestion.model_validate_json(line) for line in payload.splitlines())
    if not rows or len({(r.suite, r.id) for r in rows}) != len(rows):
        raise ValueError("qualification roster is empty or has duplicate IDs")
    return rows


def _checked_rows(rows: Iterable[dict[str, Any]], roster: tuple[QualificationQuestion, ...]) -> list[dict[str, Any]]:
    out = list(rows)
    if [(r.get("suite"), r.get("id"), r.get("question")) for r in out] != [
        (q.suite, q.id, q.question) for q in roster
    ]:
        raise ValueError("prediction IDs, ordering or questions differ from the frozen roster")
    return out


def freeze_predictions(path: Path, rows: Iterable[dict[str, Any]], roster: tuple[QualificationQuestion, ...]) -> str:
    digest = write_rows(path, _checked_rows(rows, roster))
    write_once(path.with_suffix(".sha256"), (digest + "\n").encode("ascii"))
    return digest


def load_frozen_predictions(
    path: Path, roster: tuple[QualificationQuestion, ...], *, digest: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    expected = path.with_suffix(".sha256").read_text(encoding="ascii").strip()
    payload = path.read_bytes()
    if sha256_bytes(payload) != expected or (digest is not None and digest != expected):
        raise ValueError("prediction digest mismatch")
    return expected, _checked_rows((json.loads(line) for line in payload.splitlines()), roster)


def judge_predictions(
    path: Path,
    roster: tuple[QualificationQuestion, ...],
    *,
    label_loader: Callable[[], Mapping[tuple[str, str], Any]],
    judge: Callable[[dict[str, Any], Any], dict[str, Any]],
    destination: Path,
) -> list[dict[str, Any]]:
    digest, predictions = load_frozen_predictions(path, roster)
    labels = label_loader()
    if set(labels) != {(q.suite, q.id) for q in roster}:
        raise ValueError("evaluation labels differ from the frozen roster")
    judgments = [
        {"suite": row["suite"], "id": row["id"], "prediction_sha256": digest,
         **judge(row, labels[row["suite"], row["id"]])}
        for row in predictions
    ]
    write_rows(destination, judgments)
    return judgments


def restrict_prediction_reads(
    repo: Path, *, allowed_files: Iterable[Path], allowed_roots: Iterable[Path],
) -> None:
    """Keep the trusted predictor process from opening project evaluation artifacts.

    Install only in the dedicated predictor subprocess. Outside-project Python
    installation and system libraries are available to the existing runtime.
    The launcher supplies an explicit allowlist of local serving inputs.
    """
    root = repo.resolve()
    files = frozenset(p.resolve() for p in allowed_files)
    roots = tuple(p.resolve() for p in allowed_roots)

    def check(event: str, args: tuple[Any, ...]) -> None:
        if event != "open" or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        if path == root or not path.is_relative_to(root):
            return
        relative = path.relative_to(root)
        if path.name in {
            "judgments.jsonl",
            "judgments-v2.jsonl",
            "judgments-m6.jsonl",
            "shadow-judgments.jsonl",
            "ragas-inputs.jsonl",
            "m30-locators.jsonl",
            "review-package.jsonl",
            "review-key-map.json",
            "independent-review.jsonl",
            "dispute-review.jsonl",
        }:
            raise PermissionError(f"predictor cannot open evaluation artifacts: {path.name}")
        if path in files or any(path.is_relative_to(allowed) for allowed in roots):
            return
        if relative.parts[0] in {"src", "scripts", "configs", "tests"} and path.suffix in {".py", ".pyc"}:
            return
        raise PermissionError(f"predictor input is outside the serving allowlist: {path.name}")

    sys.addaudithook(check)
