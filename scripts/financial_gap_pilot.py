"""Paired Groq diagnostics only for unmeasured requests. Never score or merge with final outputs."""

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path

from scripts.qualify_product import _worker, _offline_environment, _budget, _profiles
from src.evaluation.qualification_receipts import (
    load_frozen_predictions,
    write_once,
    write_rows,
    sha256_bytes,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("offline", type=Path)
    parser.add_argument("--effort", required=True, choices=("low", "medium", "auto"))
    parser.add_argument("--approved-rates", required=True, type=Path)
    args = parser.parse_args()
    _offline_environment()
    from scripts.financebench_105 import roster

    items = roster()
    digest, rows = load_frozen_predictions(args.offline / "predictions.jsonl", items)
    if (
        json.loads((args.offline / "candidate-manifest.json").read_bytes())["mode"]
        != "offline"
    ):
        raise ValueError("Only offline diagnostics may select inference gaps")
    gaps = [
        q
        for q, row in zip(items, rows, strict=True)
        if row["measurement"] == "UNMEASURED" and row.get("prepared_context")
    ]
    if not 0 < len(gaps) <= 8:
        raise ValueError("Pilot limited to 1-8 gaps")
    root = Path(".local/milestones/financebench-quality-v2").resolve()
    args.mode = "full"
    args.suite = "financebench_105"
    from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT

    version = sha256_bytes(_SYSTEM_PROMPT.encode())[:16]
    args.out = root / "pilot" / digest / version / args.effort
    args.task_prefix = f"pilot/{digest}/{version}/{args.effort}/"
    args.budget_db = root / "shared-provider.sqlite"
    args.approved_cap_usd = Decimal("5")
    args.approved_rates = args.approved_rates.resolve()
    model = _profiles(args.approved_rates)["generator"]
    if model.input_usd_per_million < Decimal(
        "0.33"
    ) or model.output_usd_per_million < Decimal("0.71"):
        raise ValueError("Require approved generator rates")
    args.questions_sha256 = write_rows(
        args.out / "questions.jsonl", [q.model_dump() for q in gaps]
    )
    from scripts.qualify_product import _git

    lock = dict(
        git_sha=_git("rev-parse", "HEAD"),
        clean_candidate=not bool(
            _git("status", "--porcelain", "--untracked-files=all")
        ),
        mode="gap_pilot",
        effort=args.effort,
        offline_sha256=digest,
        questions_sha256=args.questions_sha256,
        rates=sha256_bytes(args.approved_rates.read_bytes()),
        prompt=sha256_bytes(_SYSTEM_PROMPT.encode()),
    )
    write_once(
        args.out / "candidate-manifest.json", json.dumps(lock, sort_keys=True).encode()
    )
    budget = _budget(args)
    if (
        budget.report()["pending_micros"]
        or budget.report()["charged_micros"] > 1_000_000
    ):
        raise ValueError("Unresolved calls or pilot allocation exhausted")
    from configs.settings import settings

    os.environ["GROQ_API_KEY"] = settings.groq_api_key.get_secret_value().strip()
    if not os.environ["GROQ_API_KEY"]:
        raise ValueError("Missing Groq key")
    if args.effort == "auto":
        del args.effort
    _worker(args)
    print(json.dumps(budget.report(), indent=2))


if __name__ == "__main__":
    main()
