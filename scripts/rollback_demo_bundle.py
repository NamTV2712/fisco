"""Atomically reactivate the previous verified PG/Cisco demo generation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.runtime.demo_bundle import DEFAULT_GENERATIONS, DEFAULT_POINTER, PROJECT_ROOT, ActiveDemoBundle


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pointer", type=Path, default=DEFAULT_POINTER)
    parser.add_argument("--generations-root", type=Path, default=DEFAULT_GENERATIONS)
    args = parser.parse_args()
    active = ActiveDemoBundle(
        PROJECT_ROOT,
        pointer_path=args.pointer,
        generations_root=args.generations_root,
    )
    state = active.rollback()
    print(json.dumps({
        "pointer": str(active.pointer_path),
        "current": state["current"],
        "previous": state["previous"],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
