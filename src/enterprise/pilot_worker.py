"""Single EDGAR acquisition process and leased PostgreSQL job executor."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from psycopg import Connection

from src.enterprise.postgres import LostLease, PilotStore, content_key
from src.ingestion.sec_client import EdgarClientError, SECEdgarClient
from src.runtime.live_sec import LiveSecService
from src.runtime.sec_fact_engine import CONCEPT_MAPPING_VERSION
from src.runtime.watchlist_monitor import WatchlistMonitor


LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 90
POLL_SECONDS = 900
GRID_VERSION = f"{CONCEPT_MAPPING_VERSION}:calc-tree-v1:html-locator-v1"


def grid_key(watchlist: dict[str, Any], cutoff: str) -> str:
    return content_key([watchlist["ciks"], cutoff, "latest_known_by_cutoff", GRID_VERSION])


class _EdgarWorkerClient(SECEdgarClient):
    def __init__(self, user_agent: str, owner: Connection):
        super().__init__(user_agent)
        self.owner = owner

    def _acquire_rate_slot(self) -> None:
        # This connection also owns the session advisory lock. A lost connection halts acquisition.
        row = self.owner.execute(
            """UPDATE pilot_edgar_rate SET next_at = GREATEST(next_at, clock_timestamp()) + interval '500 ms'
               WHERE id = 1 RETURNING EXTRACT(EPOCH FROM (next_at - interval '500 ms' - clock_timestamp())) AS wait""",
        ).fetchone()
        delay = float(row["wait"])
        if delay > 0:
            time.sleep(delay)


class _PilotWatchlists(WatchlistMonitor):
    """Run the existing monitor against a transaction-ready PostgreSQL snapshot."""

    def __init__(self, service: LiveSecService, store: PilotStore, workspace: str):
        super().__init__(service, require_disclosed_period=True)
        self.rows = store.watchlists(workspace)
        ciks = sorted({cik for watchlist in self.rows for cik in watchlist["ciks"]})
        self.state = store.monitor_state(workspace, ciks)
        self.saved_watchlist: dict[str, Any] = {}

    def list_watchlists(self) -> list[dict[str, Any]]:
        return self.rows

    def _load_json(self, path: Path, default: dict[str, Any]) -> dict[str, Any]:
        if path == self.events_path:
            return self.state
        return {**default, "watchlists": {w["watchlist_id"]: w for w in self.rows}}

    def _save_json(self, path: Path, payload: dict[str, Any]) -> None:
        if path == self.events_path:
            self.state = payload
        else:
            self.saved_watchlist = payload


class PilotWorker:
    def __init__(
        self,
        store: PilotStore,
        service: LiveSecService,
        workspace: str,
        *,
        vn_provider: Any | None = None,
    ):
        self.store = store
        self.service = service
        self.workspace = workspace
        self._vn_provider = vn_provider
        self.worker = uuid.uuid4().hex

    def _get_vn_provider(self) -> Any:
        if self._vn_provider is None:
            from src.ingestion.vn_pdf_store import VnPilotCache
            from src.runtime.vietnam_provider import VietnamVasProvider

            self._vn_provider = VietnamVasProvider(
                cache=VnPilotCache.public_view(self.service.root / "vn-pilot"),
                auto_fetch_top50=False,
                auto_fetch_hose=False,
            )
        return self._vn_provider

    def _research_result(self, job, response):
        payload = job["payload_json"]
        request_id = job["job_id"]
        result = {**response, "request_id": request_id, "market": payload["market"],
                  "knowledge_as_of": payload["cutoff"]}
        fingerprint = content_key(result.get("sources") or [])
        result["evidence_fingerprint"] = fingerprint

        def persist(db: Connection) -> None:
            self.store.insert_evidence_ledger(
                db, job["workspace_id"], request_id=request_id, evidence_fingerprint=fingerprint,
                knowledge_as_of=payload["cutoff"], snapshot=result, market=payload["market"],
                provider="sec_edgar" if payload["market"] == "US_SEC" else "vietnam_vas",
                rendered_digest=content_key(result),
            )
            self.store.audit(db, job["workspace_id"], payload["actor"], payload["role"], "research.query", request_id)

        return result, persist

    def process(self, job: dict[str, Any]) -> tuple[dict[str, Any], Callable[[Connection], None] | None]:
        payload = job["payload_json"]
        kind = job["job_type"]
        workspace = job["workspace_id"]
        if kind == "research_query" and payload["market"] == "US_SEC":
            res = self.service.answer_live_question(
                payload["question"], knowledge_as_of=payload["cutoff"], language=payload["language"],
                market=payload["market"], selected_source_id=payload.get("selected_source_id"),
            )
            return self._research_result(job, res)
        if kind in {"vn_query", "research_query"}:
            vn_prov = self._get_vn_provider()
            res = vn_prov.answer_question(
                str(payload["question"]),
                knowledge_as_of=payload.get("cutoff"),
                language=str(payload.get("language") or "vi"),
                **({"requested_scope": payload["scope"]} if payload.get("scope") else {}),
                **({"selected_source_id": payload["selected_source_id"]} if payload.get("selected_source_id") else {}),
            )
            if kind == "research_query":
                return self._research_result(job, res)
            srcs = list(res.get("sources") or [])
            pdf_tags = sorted(
                {
                    f"{s.get('source_id') or s.get('filing_id')}:{str(s.get('content_sha256') or '')[:19]}"
                    for s in srcs
                    if s.get("source_id") or s.get("filing_id")
                }
            )
            audit_target = ",".join(pdf_tags)[:200] if pdf_tags else f"vn_query:{res.get('status', 'ABSTAIN')}"

            def audit_vn(db: Connection) -> None:
                self.store.audit(
                    db,
                    workspace,
                    str(payload.get("actor") or "worker"),
                    str(payload.get("role") or "analyst"),
                    "vn.query",
                    audit_target,
                )

            return {**res, "market": "VN_HOSE", "workspace_id": workspace, "pdf_versions": pdf_tags}, audit_vn
        if kind == "watchlist":
            monitor = _PilotWatchlists(self.service, self.store, workspace)
            watchlist_id = "wl-" + content_key([workspace, payload["name"].strip().casefold()])[:24]
            record = monitor.save_watchlist(payload["name"], payload["issuers"], watchlist_id=watchlist_id)

            def save_watchlist(db: Connection) -> None:
                self.store.save_watchlist(db, workspace, record)
                self.store.audit(db, workspace, payload["actor"], payload["role"], "watchlist.save", watchlist_id)

            return record, save_watchlist
        if kind == "poll":
            monitor = _PilotWatchlists(self.service, self.store, workspace)
            poll = monitor.poll_watchlists(knowledge_as_of=payload.get("cutoff"), force=payload.get("force", True))
            new = set(poll["newly_observed_accessions"])
            return poll, lambda db: self.store.save_poll(db, workspace, monitor.state, new)
        if kind == "comparison":
            from src.enterprise.auth_rbac import EnterprisePrincipal
            from src.runtime.comparison_service import execute_on_demand_comparison
            from src.runtime.sec_fact_engine import PEER_GRID_KPIS

            comp_id = str(payload.get("comparison_id") or ("cmp-" + uuid.uuid4().hex[:16]))
            kpis = tuple(payload.get("kpis") or PEER_GRID_KPIS)
            comp = execute_on_demand_comparison(
                self.service,
                payload["issuers"],
                kpis=kpis,
                knowledge_as_of=payload["cutoff"],
                display_quarters=int(payload.get("display_quarters", 8)),
                revision_policy=str(payload.get("revision_policy") or "latest_known_by_cutoff"),
                requested_currency="USD",
                requested_period=payload.get("requested_period"),
                language=str(payload.get("language") or "en"),
            )
            principal_obj = EnterprisePrincipal(
                subject=str(payload.get("actor") or "worker"),
                email=str(payload.get("actor") or "worker"),
                workspace_id=workspace,
                role=str(payload.get("role") or "analyst"),
                issuer="pilot",
            )
            result_to_store = {
                **(comp.get("grid") or {}),
                "comparison_request_meta": {
                    "requested_period": comp.get("requested_period"),
                    "language": comp.get("language") or "en",
                    "display_quarters": comp.get("display_quarters", 8),
                    "revision_policy": comp.get("revision_policy") or "latest_known_by_cutoff",
                    "requested_currency": comp.get("requested_currency") or "USD",
                    "kpis": list(kpis),
                    "verified_cells": comp.get("verified_cells", 0),
                    "requested_cells": comp.get("requested_cells", 0),
                    "cell_fraction": comp.get("cell_fraction"),
                    "status_label": comp.get("status_label"),
                },
            }
            saved = self.store.save_comparison_revision(
                principal=principal_obj,
                comparison_id=comp_id,
                title=payload.get("title"),
                knowledge_as_of=comp["knowledge_as_of"],
                requested_issuers=comp["requested_issuers"],
                kpis=list(kpis),
                status=comp["status"],
                evidence_fingerprint=comp["evidence_fingerprint"],
                issuer_statuses=comp["issuer_statuses"],
                result_payload=result_to_store,
                chart_spec=comp.get("chart_spec") or {},
            )
            return {**comp, "comparison_id": comp_id, "revision_id": saved["revision_id"], "revision_number": saved["revision_number"]}, None
        if kind == "comparison_select_issuer":
            from src.enterprise.auth_rbac import EnterprisePrincipal
            from src.runtime.comparison_service import execute_on_demand_comparison
            from src.runtime.sec_fact_engine import PEER_GRID_KPIS

            comp_id = str(payload["comparison_id"])
            prev = self.store.get_comparison_revision(workspace, comp_id)
            prev_issuers = [str(s.get("query") or s.get("cik") or "") for s in (prev.get("issuer_statuses") or []) if s]
            target_norm = str(payload["query"]).strip().casefold()
            clean_cik = str(payload["selected_cik"]).strip().zfill(10)
            replaced = False
            updated_issuers: list[str] = []
            for item in prev_issuers:
                if not replaced and item.strip().casefold() == target_norm:
                    updated_issuers.append(clean_cik)
                    replaced = True
                else:
                    updated_issuers.append(item)
            if not replaced:
                updated_issuers.append(clean_cik)
            prev_result = prev.get("result") or {}
            req_meta = prev_result.get("comparison_request_meta") or {}
            kpis = tuple(req_meta.get("kpis") or prev_result.get("kpis") or PEER_GRID_KPIS)
            prev_period = req_meta.get("requested_period")
            prev_lang = str(req_meta.get("language") or (prev.get("chart_spec") or {}).get("language") or "en")
            prev_dq = int(req_meta.get("display_quarters") or prev_result.get("display_quarters") or 8)
            prev_rev_pol = str(req_meta.get("revision_policy") or prev_result.get("revision_policy") or "latest_known_by_cutoff")
            prev_ccy = req_meta.get("requested_currency") or "USD"
            comp = execute_on_demand_comparison(
                self.service,
                updated_issuers,
                kpis=kpis,
                knowledge_as_of=prev["knowledge_as_of"],
                display_quarters=prev_dq,
                revision_policy=prev_rev_pol,
                requested_currency=prev_ccy,
                requested_period=prev_period,
                language=prev_lang,
            )
            principal_obj = EnterprisePrincipal(
                subject=str(payload.get("actor") or "worker"),
                email=str(payload.get("actor") or "worker"),
                workspace_id=workspace,
                role=str(payload.get("role") or "analyst"),
                issuer="pilot",
            )
            result_to_store = {
                **(comp.get("grid") or {}),
                "comparison_request_meta": {
                    "requested_period": prev_period,
                    "language": prev_lang,
                    "display_quarters": prev_dq,
                    "revision_policy": prev_rev_pol,
                    "requested_currency": prev_ccy,
                    "kpis": list(kpis),
                    "verified_cells": comp.get("verified_cells", 0),
                    "requested_cells": comp.get("requested_cells", 0),
                    "cell_fraction": comp.get("cell_fraction"),
                    "status_label": comp.get("status_label"),
                },
            }
            saved = self.store.save_comparison_revision(
                principal=principal_obj,
                comparison_id=comp_id,
                title=None,
                knowledge_as_of=prev["knowledge_as_of"],
                requested_issuers=comp["requested_issuers"],
                kpis=list(kpis),
                status=comp["status"],
                evidence_fingerprint=comp["evidence_fingerprint"],
                issuer_statuses=comp["issuer_statuses"],
                result_payload=result_to_store,
                chart_spec=comp.get("chart_spec") or {},
            )
            return {**comp, "comparison_id": comp_id, "revision_id": saved["revision_id"], "revision_number": saved["revision_number"]}, None
        watchlist = payload["watchlist"]
        cutoff = payload["cutoff"]
        if kind == "explanation":
            result = self._explain(watchlist, cutoff, payload["margin"])
            return result, None
        key = grid_key(watchlist, cutoff)
        version = self.store.grid_version(watchlist["ciks"], cutoff)
        grid = self.store.grid(workspace, key, version)
        if grid is None:
            grid = self.service.build_peer_grid(watchlist["ciks"], knowledge_as_of=cutoff, requested_currency="USD")
        if kind == "grid":
            return grid, lambda db: self.store.save_grid(db, workspace, key, version, grid)
        if kind != "brief":
            raise ValueError("Unsupported job type.")
        explanations = []
        if payload.get("explanation_job_id"):
            previous = self.store.job(workspace, payload["explanation_job_id"])
            if not previous or previous["job_type"] != "explanation" or previous["status"] != "COMPLETED":
                raise ValueError("Select a completed margin explanation.")
            result = previous["result_json"]
            if result["status"] != "VERIFIED" or result["knowledge_as_of"] != cutoff or result.get("cik") not in watchlist["ciks"]:
                raise ValueError("The selected margin explanation does not match the briefing scope.")
            explanations.append(result)
        brief = self.store.prepare_brief(
            title=payload["title"], workspace_id=workspace, author=payload["actor"],
            grid=grid, alerts=[], management_explanations=explanations,
        )

        def save_brief(db: Connection) -> None:
            self.store.save_grid(db, workspace, key, version, grid)
            self.store.save_brief(db, brief)
            self.store.audit(db, workspace, payload["actor"], payload["role"], "brief.create", brief["brief_id"])

        return {"brief_id": brief["brief_id"]}, save_brief

    def _explain(self, watchlist: dict[str, Any], cutoff: str, margin: dict[str, Any]) -> dict[str, Any]:
        resolve = self.service.resolve_issuer(margin["issuer"])
        if resolve.status != "resolved" or resolve.match is None:
            raise ValueError("The issuer could not be resolved.")
        if str(resolve.match.cik).zfill(10) not in watchlist["ciks"]:
            raise ValueError("The issuer must belong to this watchlist.")
        policy = os.getenv("FILINGSCOPE_MARGIN_POLICY", "lexical")
        start = self.service.explain_margin_change(
            **margin, knowledge_as_of=cutoff, policy=policy, allow_neural_models=(policy != "lexical"),
        )
        return start

    def run_one(self) -> bool:
        job = self.store.claim(self.workspace, self.worker, lease_seconds=LEASE_SECONDS)
        if job is None:
            return False
        stop = threading.Event()

        def heartbeat() -> None:
            while not stop.wait(LEASE_SECONDS / 3):
                try:
                    if not self.store.renew(job, lease_seconds=LEASE_SECONDS):
                        return
                except Exception:
                    LOGGER.exception("Job lease renewal failed")

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        started = time.perf_counter()
        before = self.service.client.request_count if self.service.client is not None else 0
        try:
            result, effect = self.process(job)
            after = self.service.client.request_count if self.service.client is not None else 0
            trace = {
                "trace_id": job["job_id"], "attempt": job["attempts"], "sec_requests": after - before,
                "source_mode": "live_sec" if self.service.client is not None else "offline_replay",
                "queue_ms": max(0, (datetime.now(UTC) - job["created_at"]).total_seconds() * 1000
                                - (time.perf_counter() - started) * 1000),
                "worker_ms": (time.perf_counter() - started) * 1000,
            }
            self.store.finish(job, result, trace, effect)
        except LostLease:
            LOGGER.warning("Discarded result from expired job lease %s", job["job_id"])
        except (ValueError, KeyError) as exc:
            self.store.fail(job, str(exc), retry=False)
        except (EdgarClientError, OSError):
            LOGGER.exception("Source unavailable for pilot job %s", job["job_id"])
            self.store.fail(job, "SEC source temporarily unavailable", retry=True)
        except Exception:
            LOGGER.exception("Pilot job %s failed", job["job_id"])
            self.store.fail(job, "Job processing failed", retry=True)
        finally:
            stop.set()
            thread.join(timeout=6)
        return True


def run_worker(*, store: PilotStore, workspace: str, cache_root: Path, user_agent: str | None) -> None:
    with store.connection(autocommit=True) as owner:
        row = owner.execute("SELECT pg_try_advisory_lock(825487, 2) AS owned").fetchone()
        if not row["owned"]:
            raise RuntimeError("A pilot acquisition worker already owns this database.")
        client = _EdgarWorkerClient(user_agent, owner) if user_agent is not None else None
        from src.runtime.neuro_symbolic import build_env_intent_llm

        intent_llm = build_env_intent_llm(offline=client is None)
        worker = PilotWorker(
            store,
            LiveSecService(root=cache_root, client=client, intent_fallback_llm=intent_llm),
            workspace,
        )
        last_slot = None
        while True:
            slot = int(time.time()) // POLL_SECONDS
            if last_slot != slot:
                store.enqueue(workspace, "poll", {}, f"scheduled-poll:{slot}")
                last_slot = slot
            if not worker.run_one():
                time.sleep(0.5)
