"""Prepare and verify the FTS5 Research Lab sidecar for the active PG/Cisco demo generation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.runtime.demo_bundle import DEFAULT_GENERATIONS, DEFAULT_POINTER, PROJECT_ROOT, ActiveDemoBundle
from src.runtime.research_lab import DEFAULT_LAB_SIDECAR_ROOT, ensure_lab_sidecar


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pointer", type=Path, default=DEFAULT_POINTER)
    parser.add_argument("--generations-root", type=Path, default=DEFAULT_GENERATIONS)
    parser.add_argument("--sidecar-root", type=Path, default=DEFAULT_LAB_SIDECAR_ROOT)
    args = parser.parse_args()

    active = ActiveDemoBundle(
        PROJECT_ROOT,
        pointer_path=args.pointer,
        generations_root=args.generations_root,
    )
    bundle = active.resolve_current_bundle()
    sidecar_root = args.sidecar_root if args.sidecar_root.is_absolute() else PROJECT_ROOT / args.sidecar_root
    sidecar_dir = ensure_lab_sidecar(bundle, sidecar_root)
    print(json.dumps({
        "bundle": str(bundle),
        "generation_id": bundle.name,
        "sidecar_dir": str(sidecar_dir),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
