"""Run the FiSco local SEC MCP server over stdio."""

from __future__ import annotations

import argparse
from pathlib import Path

from configs.settings import settings
from src.ingestion.sec_client import SECEdgarClient
from src.mcp.sec_server import run_mcp_stdio
from src.runtime.live_sec import LiveSecService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live-sec-dir",
        type=Path,
        default=Path(".local/filingscope/live-sec"),
        help="Shared local cache and generation directory for Live SEC",
    )
    parser.add_argument(
        "--vn-dir",
        type=Path,
        default=Path(".local/vn-pilot"),
        help="Shared local cache directory for Vietnam HOSE/VAS filings",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Serve strictly from the verified local cache with zero network requests",
    )
    parser.add_argument(
        "--no-sdk",
        action="store_true",
        help="Use the built-in stdio JSON-RPC 2.0 transport directly",
    )
    parser.add_argument(
        "--no-llm-nlu",
        action="store_true",
        help="Disable Groq structured NLU fallback for Live SEC",
    )
    args = parser.parse_args()

    client = None
    if not args.offline:
        ua = settings.sec_user_agent.strip()
        if "@" not in ua:
            parser.error("SEC_USER_AGENT with a real contact email is required unless --offline is set")
        client = SECEdgarClient(ua)

    from src.runtime.neuro_symbolic import build_env_intent_llm
    from src.runtime.vietnam_provider import VietnamVasProvider

    intent_llm = None if args.no_llm_nlu else build_env_intent_llm(offline=args.offline)
    service = LiveSecService(root=args.live_sec_dir, client=client, intent_fallback_llm=intent_llm)
    vn_provider = VietnamVasProvider(
        root=args.vn_dir,
        auto_fetch_top50=not args.offline,
        auto_fetch_hose=not args.offline,
    )
    run_mcp_stdio(service, vn_provider=vn_provider, prefer_official_sdk=not args.no_sdk)


if __name__ == "__main__":
    main()
