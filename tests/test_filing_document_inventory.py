"""WP2 tests: fiscal document inventory, cover recovery, statement date resolution, and subset manifests."""

from __future__ import annotations

from datetime import date

import numpy as np

from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.statement_columns import parse_statement_columns
from src.research.filing_inventory import FilingDocumentInventory, build_subset_manifest


class _FakePages:
    def __init__(self, docs: dict[str, dict[int, str]], statements=None, pdf_sha256=None, recovered=None):
        self._docs = docs
        self.statements = statements or {}
        self.pdf_sha256 = pdf_sha256 or {d: f"sha256:{idx:064x}" for idx, d in enumerate(docs, 1)}
        self._page_numbers = {d: tuple(sorted(pgs)) for d, pgs in docs.items()}
        self._recovered = recovered or {}

    def get(self, document: str, page_number: int) -> str | None:
        return self._docs.get(document, {}).get(page_number)

    def recover_page_text(self, document: str, page_number: int):
        return self._recovered.get((document, page_number))


class _RecCover:
    def __init__(self, text: str, method: str = "pdfium_native_page"):
        self.text = text
        self.method = method
        self.pdf_sha256 = "sha256:" + "a" * 64


def test_january_february_and_52_53_week_fiscal_year_ends():
    # 1. Retail FY ending January 31, 2020 (FY2020)
    # 2. 52/53-week FY ending January 1, 2023 labeled FY2022
    # 3. Retail 10-Q FY2024 Q2 ending July 29, 2023 (empty p0 recovered via PDFium)
    # 4. Earnings release with quarterly + full-year columns
    # 5. Conflicting publisher metadata vs cover
    docs = {
        "RETAIL_2020_10K": {
            0: "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nFor the fiscal year ended January 31, 2020\nRetail Corp",
            50: "Consolidated Statements of Income\n(Amounts in millions)\nFiscal Years Ended January 31,\n2020 2019 2018\nNet sales $ 500,000 490,000 480,000",
        },
        "HEALTH_2022_10K": {
            0: "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nFor the fiscal year ended January 1, 2023\nHealth Inc.",
            45: "CONSOLIDATED BALANCE SHEETS\nAt January 1, 2023 and January 2, 2022\n(Dollars in Millions)\n2022 2021\nTotal assets $ 187,378 182,018",
            46: "CONSOLIDATED STATEMENTS OF EARNINGS\n(Dollars in Millions)\n2022 2021 2020\nCost of products sold $ 31,089 29,855 28,427\nNet earnings $ 17,941 20,878 14,714",
        },
        "RETAIL_2024Q2_10Q": {
            0: "",
            1: "Table of Contents\nFORM 10-Q FOR THE QUARTER ENDED JUL Y 29, 2023",
        },
        "HEALTH_2022Q4_EARNINGS": {
            0: "FOR IMMEDIATE RELEASE\n2022 Fourth-Quarter reported sales and full year 2022 results",
        },
        "CONFLICT_DOC": {
            0: "FORM 10-K\nFor the fiscal year ended December 31, 2018\nConflict Co",
        },
    }
    recovered = {
        ("RETAIL_2024Q2_10Q", 0): _RecCover("FORM 10-Q\nFor the quarterly period ended July 29, 2023\nSecond Quarter FY2024"),
    }
    pages = _FakePages(
        docs,
        statements={
            "RETAIL_2020_10K": ((50, "duration"),),
            "HEALTH_2022_10K": ((45, "instant"), (46, "duration")),
        },
        recovered=recovered,
    )
    chunks = [
        {"document_id": "RETAIL_2020_10K", "company": "Retail Corp", "doc_type": "10-K", "reporting_periods": ["2020"]},
        {"document_id": "HEALTH_2022_10K", "company": "Health Inc.", "doc_type": "10-K", "reporting_periods": ["2022"]},
        {"document_id": "RETAIL_2024Q2_10Q", "company": "Retail Corp", "doc_type": "10-Q", "reporting_periods": ["2024"]},
        {"document_id": "HEALTH_2022Q4_EARNINGS", "company": "Health Inc.", "doc_type": "EARNINGS", "reporting_periods": ["2022"]},
        {"document_id": "CONFLICT_DOC", "company": "Conflict Co", "doc_type": "10-Q", "reporting_periods": ["2022"]},
    ]
    inv = FilingDocumentInventory.build(pages, chunks)

    r_ret = inv.get("RETAIL_2020_10K")
    assert r_ret is not None
    assert r_ret.filing_form == "10-K"
    assert r_ret.reporting_end_date == date(2020, 1, 31)
    assert r_ret.fiscal_year_label == 2020
    assert "FY2018" in r_ret.comparative_periods

    r_hlth = inv.get("HEALTH_2022_10K")
    assert r_hlth is not None
    assert r_hlth.reporting_end_date == date(2023, 1, 1)
    assert r_hlth.fiscal_year_label == 2022
    assert r_hlth.statement_availability["balance_sheet"] == (45,)
    assert r_hlth.statement_availability["income_statement"] == (46,)

    # Verify both 52/53-week balance sheet and comparative earnings parse with confirmed_period_end
    bs_parse = parse_statement_columns(
        docs["HEALTH_2022_10K"][45],
        form="10-K",
        fiscal_year=r_hlth.fiscal_year_label,
        confirmed_period_end=r_hlth.reporting_end_date,
        exact_balance_sheet=True,
    )
    assert any(v.metric_id == "total_assets" and v.period == "FY2022" for v in bs_parse.values)

    is_parse = parse_statement_columns(
        docs["HEALTH_2022_10K"][46],
        form="10-K",
        fiscal_year=r_hlth.fiscal_year_label,
        confirmed_period_end=r_hlth.reporting_end_date,
    )
    assert any(v.metric_id == "cost_of_revenue" and v.period == "FY2022" for v in is_parse.values)
    assert any(v.metric_id == "net_income" and v.period == "FY2022" for v in is_parse.values)

    r_q2 = inv.get("RETAIL_2024Q2_10Q")
    assert r_q2 is not None
    assert r_q2.metadata_source == "pdfium_native_page"
    assert r_q2.reporting_end_date == date(2023, 7, 29)
    assert r_q2.fiscal_quarter == 2
    assert r_q2.fiscal_year_label == 2024

    r_earn = inv.get("HEALTH_2022Q4_EARNINGS")
    assert r_earn is not None
    assert r_earn.filing_form == "EARNINGS"
    assert r_earn.fiscal_quarter == 4
    assert r_earn.fiscal_year_label == 2022

    r_conf = inv.get("CONFLICT_DOC")
    assert r_conf is not None
    assert len(r_conf.conflicts) >= 2

    # Document ranking stays strictly within authorized_documents and prefers requested form/period
    plan_q2 = compile_financial_question_plan("What was Retail Corp's Q2 FY2024 cash?", issuer_context="Retail Corp")
    ranked = inv.rank_documents(plan_q2, ("RETAIL_2020_10K", "RETAIL_2024Q2_10Q"))
    assert ranked[0] == "RETAIL_2024Q2_10Q"
    assert set(ranked) == {"RETAIL_2020_10K", "RETAIL_2024Q2_10Q"}


def test_exposed_60_documents_inventory_and_subset_manifests(financebench_105_roster):
    from scripts import financebench_105 as fb105
    from scripts import financebench_dev_pack as pack
    from src.evaluation.filing_dev import development_vectors
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    roster = financebench_105_roster
    expected_counts = {
        fb105.DEV: (33, 10449),
        fb105.VAL: (27, 9993),
    }
    for suite, root in ((fb105.DEV, pack.DEV_PACK), (fb105.VAL, fb105.VALIDATION)):
        companies = {q.issuer for q in roster if q.suite == suite}
        chunks, vectors = development_vectors(companies, run=root)
        pages = FrozenPdfPages.from_run(root / "pages.jsonl", root)
        inv = FilingDocumentInventory.build(pages, chunks)
        exp_docs, exp_pts = expected_counts[suite]
        assert len(inv.records) == exp_docs
        for doc_id, rec in inv.records.items():
            assert rec.filing_form is not None, f"Missing form for {doc_id}"
            assert rec.fiscal_year_label is not None, f"Missing FY label for {doc_id}"
        subset = build_subset_manifest(root, chunks, vectors, inventory=inv)
        assert subset["actual_point_count"] == exp_pts
        assert subset["vector_dimension"] == 768
        assert subset["document_count"] == exp_docs
        assert subset["parent_point_count"] == 28849
        assert isinstance(subset["subset_manifest_sha256"], str) and len(subset["subset_manifest_sha256"]) == 64

    # Verify J&J FY2022 10-K statement pages parse with verified fiscal metadata
    val_pages = FrozenPdfPages.from_run(fb105.VALIDATION / "pages.jsonl", fb105.VALIDATION)
    val_chunks, _ = development_vectors({q.issuer for q in roster if q.suite == fb105.VAL}, run=fb105.VALIDATION)
    val_inv = FilingDocumentInventory.build(val_pages, val_chunks)
    jnj = val_inv.get("JOHNSON_JOHNSON_2022_10K")
    assert jnj is not None
    assert jnj.reporting_end_date == date(2023, 1, 1)
    assert jnj.fiscal_year_label == 2022

    # Check validation statement pages parse recovery (Experiment A + J&J resolution)
    parsed_val_stmts = 0
    total_val_stmts = 0
    for doc_id, stmts in val_pages.statements.items():
        rec = val_inv.get(doc_id)
        if rec is None or rec.filing_form not in {"10-K", "10-Q"} or rec.fiscal_year_label is None:
            continue
        for pg, _ in stmts:
            txt = val_pages.get(doc_id, pg) or ""
            res = parse_statement_columns(
                txt,
                form=rec.filing_form,
                fiscal_year=rec.fiscal_year_label,
                quarter=rec.fiscal_quarter,
                confirmed_period_end=rec.reporting_end_date,
                exact_balance_sheet=True,
            )
            if res.recognized:
                total_val_stmts += 1
                if res.values:
                    parsed_val_stmts += 1
    assert total_val_stmts >= 25
    assert parsed_val_stmts / total_val_stmts >= 0.80, f"Only {parsed_val_stmts}/{total_val_stmts} val statements parsed"


def test_subset_manifest_rejects_mismatched_vector_count(tmp_path):
    chunks = [{"document_id": "D1", "chunk_id": "c1"}, {"document_id": "D1", "chunk_id": "c2"}]
    bad_vecs = np.zeros((1, 768), dtype=np.float32)
    try:
        build_subset_manifest(tmp_path, chunks, bad_vecs)
    except ValueError as err:
        assert "Subset vector rows" in str(err)
    else:
        raise AssertionError("Expected ValueError for mismatched vector rows")
