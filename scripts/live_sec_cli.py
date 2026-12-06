"""Real CLI subprocess entrypoint for Live SEC question answering (M6.5 parity)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from configs.settings import settings
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", required=True, help="Financial question to answer via Live SEC.")
    parser.add_argument("--live-sec-dir", type=Path, default=Path(".local/filingscope/live-sec"))
    parser.add_argument("--knowledge-as-of", default=None, help="ISO date cutoff YYYY-MM-DD.")
    parser.add_argument("--language", default="auto", choices=["auto", "en", "vi"])
    parser.add_argument("--offline", action="store_true", help="Replay strictly from local SourceCache.")
    parser.add_argument("--no-llm-nlu", action="store_true", help="Disable Groq structured NLU fallback.")
    args = parser.parse_args(argv)

    client = None
    if not args.offline:
        ua = settings.sec_user_agent.strip()
        if "@" not in ua:
            parser.error("SEC_USER_AGENT with a real contact email is required unless --offline is set")
        client = SECEdgarClient(ua)

    from src.runtime.neuro_symbolic import build_env_intent_llm

    intent_llm = None if args.no_llm_nlu else build_env_intent_llm(offline=args.offline)
    service = LiveSecService(root=args.live_sec_dir, client=client, intent_fallback_llm=intent_llm)
    result = service.answer_live_question(
        args.question,
        knowledge_as_of=args.knowledge_as_of,
        language=args.language,
    )
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
