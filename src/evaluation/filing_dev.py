"""Offline inputs and independent scoring for the fixed FinanceBench development split."""

import hashlib
import json
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np

from configs.financebench import P1_CORPUS_FINGERPRINT, P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN
from src.evaluation.financebench_dataset import build_company_splits
from src.evaluation.replay_comparison import claim_linked_zero_based_pages, evaluate_final_result_and_format
from src.retrieval.canonical_json import canonical_sha256


DEV_QUESTIONS_DIGEST = "6301a053ededa2ce62574cb04ed0c208f51576c9e3191fb15a056c7d17795ca3"
FINANCEBENCH_SOURCE_PATH = Path("data/financebench/source/financebench_open_source.jsonl")
DEFAULT_RECEIPT = Path(".local/release-20261220/final-440c074/financebench-dev/statement.jsonl")


def source_fingerprint():
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    paths = sorted([*(root / "src").rglob("*.py"), *(root / "scripts").glob("*.py")])
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def grader_fingerprint():
    """Return SHA-256 over the SEC/VN frozen scoring modules so replays track grader identity."""
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for rel in (
        "src/evaluation/filing_dev.py",
        "src/evaluation/replay_comparison.py",
        "src/evaluation/visible_vn.py",
        "scripts/run_filing_evidence_replay.py",
    ):
        path = root / rel
        digest.update(rel.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def development_inputs(receipt=None, *, source_path: Path = FINANCEBENCH_SOURCE_PATH):
    if not source_path.is_file():
        raise FileNotFoundError(
            f"Missing FinanceBench source file: {source_path}. "
            "Reconstruct with: python -m scripts.download_financebench"
        )
    if receipt is not None:
        receipt_path = Path(receipt)
        if not receipt_path.is_file():
            raise FileNotFoundError(f"Missing FinanceBench receipt file: {receipt_path}")
        rows = [
            r
            for line in receipt_path.read_bytes().splitlines()
            if line and (r := json.loads(line)).get("type") == "prediction"
        ]
    else:
        raw_records = [json.loads(line) for line in source_path.read_bytes().splitlines() if line]
        splits = build_company_splits(raw_records)
        dev_records = sorted(
            (r for r in raw_records if splits.get(r["company"]) == "development"),
            key=lambda r: r["financebench_id"],
        )
        rows = [
            {
                "case_id": r["financebench_id"],
                "question": r["question"],
                "company": r["company"],
                "doc_name": r["doc_name"],
            }
            for r in dev_records
        ]
    questions = sorted((r["case_id"], r["question"]) for r in rows)
    key = json.dumps(questions, ensure_ascii=False, separators=(",", ":")).encode()
    if len(questions) != 60 or hashlib.sha256(key).hexdigest() != DEV_QUESTIONS_DIGEST:
        raise ValueError("Input split does not match the frozen development questions")
    allow = dict(questions)
    labels = {}
    with source_path.open("rb") as f:
        for line in f:
            match = re.search(rb'"financebench_id"\s*:\s*"(financebench_id_\d+)"', line)
            if match and match[1].decode() in allow:
                label = json.loads(line)
                cid = label["financebench_id"]
                if label["question"] != allow[cid] or cid in labels:
                    raise ValueError("Conflicting development label")
                labels[cid] = label
    if labels.keys() != allow.keys():
        raise ValueError("Incomplete development gold")
    return rows, labels


def development_vectors(companies, run=P1_RUN):
    """Filter by split membership before parsing chunk text. Verify the entire artifact by hash."""
    em = json.loads((run / "embedding_manifest.json").read_bytes())
    im = json.loads((run / "index_manifest.json").read_bytes())
    if (im["index_id"] != P1_INDEX_ID or im["embedding_manifest_sha256"] != canonical_sha256(em)
            or em["corpus_fingerprint"] != P1_CORPUS_FINGERPRINT or em["embedding_model_revision"] != P1_EMBEDDING_REVISION):
        raise ValueError("Wrong frozen embedding manifest")
    digest = hashlib.sha256()
    chosen = []
    with (run / "embedded_chunks.jsonl").open("rb") as f:
        for line in f:
            digest.update(line)
            company = re.search(rb'"company"\s*:\s*("(?:[^"\\]|\\.)*")', line)
            if company and json.loads(company[1]) in companies:
                chosen.append(json.loads(line))
    if "sha256:" + digest.hexdigest() != em["embedded_file_sha256"] or not chosen:
        raise ValueError("Invalid frozen embedding artifact")
    chosen.sort(key=lambda c: c["chunk_id"])
    vectors = np.asarray([c.pop("embedding") for c in chosen], dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(vectors).all() or (norms == 0).any():
        raise ValueError("Invalid embedding values")
    return chosen, vectors / norms


def _visible_claim_tokens(text):
    text = text.casefold().replace("−", "-").replace("’", "'")
    text = re.sub(r"\b(?:was|is) not (?:reported|disclosed)\b", "not reported", text)
    text = re.sub(r"\b(?:fell|decreased|declined)\b", "declined", text)
    text = re.sub(r"\bfy\s+(?=\d{4}\b)", "fy", text)
    text = re.sub(r"(?<!\w)(\d[\d,]*(?:\.\d+)?)(?!\w)",
                  lambda m: format(Decimal(m[1].replace(",", "")).normalize(), "f"), text)
    return re.findall(r"[a-z0-9]+|[%$+-]", text)


def _judge_margin(label, answer):
    gold = label["answer"]
    low = answer.casefold()
    metric = re.search(r"\b(gross|operating) margins?\b", gold, re.I)
    if metric is None:
        return None
    name = metric[1].casefold() + " margin"
    if re.search(r"\bnot (?:measured|reported|applicable|useful)\b", gold, re.I):
        return (name in low and bool(re.search(r"not (?:reported|disclosed|measured|applicable|a useful)", low))
                and re.search(r"\d\s*%", low) is None)
    expected = re.search(r"\bby\s+(\d+(?:\.\d+)?)\s*(%|pp|bps)(?!\w)", gold, re.I)
    if expected is None:
        return None
    delta = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(pp|percentage points?|bps|basis points?)\b", low)
    if delta is None or name not in low:
        return False
    magnitude = Decimal(expected[1])
    change = Decimal(delta[1]) / (100 if delta[2] in {"bps", "basis point", "basis points"} else 1)
    target = -magnitude if re.search(r"\b(?:decline|declined|decreased|fell)\b", gold, re.I) else magnitude
    if expected[2].lower() == "bps":
        target /= 100
    polarity = re.match(r"^(yes|no)\b", gold, re.I)
    if change.quantize(target, rounding=ROUND_HALF_UP) != target or (
            polarity and not re.match(rf"^\W*{polarity[1]}\b", answer, re.I)):
        return False
    if re.search(r"\b(?:due to|driven by)\b", gold, re.I):
        # Named drivers in the reference can be verified independently of the reader's wording.
        reason = re.split(r"\b(?:due to|driven by)\b", gold, flags=re.I)[-1]
        names = re.findall(r"\b(?:[A-Z][a-z]+(?: [A-Z][a-z]+)+|[A-Z]{2,})\b", reason)
        return all(n.casefold() in low for n in names) if names else None
    return True


def judge_dev_answer(label, result, *, requested_scale=None, source_chunks=None):
    """Count only content agreement plus claim-linked pages. Keep other releases visible for review."""
    cited = claim_linked_zero_based_pages(result)
    expected = {(e["doc_name"], e["evidence_page_num"]) for e in label["evidence"]}
    status = result.get("status")
    if status not in {"VERIFIED", "PARTIAL"}:
        return "withheld"
    ids = {eid for c in (result.get("verification") or {}).get("claims", []) if c["status"]=="SUPPORTED"
           for eid in c["source_ids"]}
    linked = {s["id"]:s for s in result.get("sources", []) if s["id"] in ids}
    if not cited or any((s.get("company") or "").casefold() != label["company"].casefold()
                        and s.get("document") != label["doc_name"] for s in linked.values()):
        return "unsupported_source"
    if source_chunks is not None:
        for claim in (result.get("verification") or {}).get("claims", []):
            if claim.get("type") != "financial_fact" or claim.get("status") != "SUPPORTED":
                continue
            statement = claim.get("statement") or ""
            amount = re.search(r"\b(USD|EUR|CAD)\s+(-?[\d,]+(?:\.\d+)?)(?:\s+(thousand|million|billion))?", statement)
            if amount:
                linked_chunks = {linked[sid].get("chunk_id") for sid in claim["source_ids"] if sid in linked}
                scales = {"unit":0, "thousand":3, "million":6, "billion":9}
                rendered = Decimal(amount[2].replace(",", "")).scaleb(scales[amount[3] or "unit"])
                supported = False
                for s in result["sources"]:
                    if s.get("chunk_id") not in linked_chunks or s.get("unit") != amount[1] or not s.get("value"):
                        continue
                    if s.get("period") and s["period"] not in statement:
                        continue
                    raw = str(s["value"])
                    token = re.search(r"-?[\d,]+(?:\.\d+)?",raw)
                    scale = (s.get("original_scale") or "unit").rstrip("s")
                    if not token or scale not in scales:
                        continue
                    number = Decimal(token[0].replace(",","")).scaleb(scales[scale])
                    if "(" in raw:
                        number = -abs(number)
                    outflow = bool(re.search(r"dividends|capital expenditures", statement, re.I))
                    body = source_chunks.get(s["chunk_id"],{}).get("text","")
                    if (number==rendered or outflow and abs(number)==abs(rendered)) and re.search(
                            rf"(?<![\d,.]){re.escape(token[0].lstrip('-'))}(?![\d,.])",body):
                        supported = True
                        break
                if not supported:
                    return "unsupported_source"
    if not expected <= cited:
        return "review_alternate_page"
    answer, gold = result["answer"], label["answer"]
    low = answer.lower()
    claims = (result.get("verification") or {}).get("claims", [])
    supported_text = " ".join(c.get("statement") or "" for c in claims if c.get("status") == "SUPPORTED")
    if _visible_claim_tokens(answer) != _visible_claim_tokens(supported_text):
        return "content_mismatch"
    if "shareholder proposal" in gold.lower() and "defeated" in gold.lower():
        proposal = re.search(r"report (?:by .*? )?on (.+?) was defeated", gold, re.I)
        ok = bool(proposal and proposal[1].casefold() in low and "was defeated" in low)
    elif (margin := _judge_margin(label, answer)) is not None:
        ok = margin
    else:
        typed = evaluate_final_result_and_format(question=label["question"], answer=answer,
                                                gold_answer=gold, requested_scale=requested_scale)
        if typed["typed_scored"]:
            ok = typed["typed_final_result_exact"] and typed["requested_format_adherent"] is not False
        elif gold.strip().casefold().rstrip(".") == re.sub(r"\[source \d+\]", "", low).strip(" *."):
            ok = True
        else:
            return "unjudged"
    return "grounded_correct" if ok else "content_mismatch"
