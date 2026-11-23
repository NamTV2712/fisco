"""Build an offline FTS5 sidecar for a frozen dense index."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.retrieval.sparse_fts5 import build_sparse_sidecar


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index-dir", type=Path, required=True)
    parser.add_argument("--pages", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    output_dir = args.output_dir or args.index_dir
    manifest = build_sparse_sidecar(args.index_dir, args.pages, output_dir)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
