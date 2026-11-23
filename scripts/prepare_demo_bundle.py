"""Create and atomically promote an immutable, label-free PG/Cisco demo bundle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.runtime.demo_bundle import (
    DEFAULT_GENERATIONS,
    DEFAULT_POINTER,
    PROJECT_ROOT,
    ActiveDemoBundle,
    prepare_and_promote_demo_bundle,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/acceptance-2026-v2"))
    parser.add_argument("--pointer", type=Path, default=DEFAULT_POINTER)
    parser.add_argument("--generations-root", type=Path, default=DEFAULT_GENERATIONS)
    args = parser.parse_args()

    source = args.source if args.source.is_absolute() else PROJECT_ROOT / args.source
    active = ActiveDemoBundle(
        PROJECT_ROOT,
        pointer_path=args.pointer,
        generations_root=args.generations_root,
    )
    bundle = prepare_and_promote_demo_bundle(source, active)
    state = active.status()
    print(json.dumps({
        "bundle": str(bundle),
        "pointer": str(active.pointer_path),
        "current": state["current"],
        "previous": state["previous"],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
