"""Build the private FiSco runtime archive from the repository root."""

import io
import json
import os
from pathlib import Path
import subprocess
import tarfile

from src.retrieval import model_revisions as models
from src.runtime.demo_bundle import ActiveDemoBundle

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / ".local/aws/workspace.tar"
HUB = Path(os.environ.get("FISCO_HF_HUB") or Path.home() / ".cache/huggingface/hub")
APP = (
    "compose.yaml", "deploy/compose.postgres.yml", "deploy/Dockerfile",
    "deploy/Dockerfile.dockerignore", "deploy/postgres/*.sql", "pyproject.toml", "uv.lock",
    "configs", "scripts", "src", "docs/examples/vn_pilot_sources.csv",
    "docs/examples/vn_companion_disclosures.json", "docs/examples/vn_top50_catalog.json",
)
AWS_FILES = (
    "deploy/aws/compose.aws.yml",
)
PAYLOAD = (
    "corpus.json", "filing-inventory.json", "runtime-inputs.json", "pages.jsonl",
    "filings/CSCO_FY2026_10K.pdf", "filings/PG_FY2026_10K.pdf",
    "index/corpus_chunks.jsonl", "index/embedded_chunks.jsonl",
    "index/embedding_manifest.json", "index/index_manifest.json",
    "sec/CIK0000080424.json", "sec/CIK0000858877.json", "sec/manifest.json",
)
SNAPSHOTS = (
    (models.NOMIC_MODEL_NAME, models.NOMIC_MODEL_REVISION, (
        "1_Pooling/config.json", "config.json", "config_sentence_transformers.json",
        "model.safetensors", "modules.json", "sentence_bert_config.json",
        "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt",
    )),
    (models.NOMIC_CODE_REPOSITORY, models.NOMIC_CODE_REVISION, (
        "configuration_hf_nomic_bert.py", "modeling_hf_nomic_bert.py",
    )),
)


def pack(archive: tarfile.TarFile) -> None:
    def write(name: str, data: bytes) -> None:
        entry = tarfile.TarInfo(name)
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))

    def add(name: str, source: Path, base: Path) -> None:
        # HF snapshots can link to blobs in the same cache. Never follow links outside it.
        path = source.resolve(strict=True)
        if not path.is_relative_to(base.resolve()) or not path.is_file():
            raise ValueError(f"Invalid archive source: {name}")
        entry = tarfile.TarInfo(name)
        entry.size = path.stat().st_size
        with path.open("rb") as stream:
            archive.addfile(entry, stream)

    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *APP], cwd=ROOT)
    selected = set(tracked.decode().strip("\0").split("\0"))
    selected.update(AWS_FILES)
    for name in sorted(selected):
        if Path(name).name.startswith(".env"):
            raise ValueError(f"Unexpected environment file: {name}")
        add(name, ROOT / name, ROOT)

    active = ActiveDemoBundle()
    bundle = active.resolve_current_bundle()
    state = json.loads(active.pointer_path.read_bytes())
    if state["current"]["generation_id"] != bundle.name:
        raise ValueError("Active generation changed, run packaging again")
    state["previous"] = None
    write(".local/filingscope/active.json", json.dumps(state, sort_keys=True).encode())
    for name in PAYLOAD:
        add((bundle.relative_to(ROOT) / name).as_posix(), bundle / name, bundle)

    for repo, revision, files in SNAPSHOTS:
        cache = "models--" + repo.replace("/", "--")
        # Transformers also resolves the custom model code by branch when offline.
        write(f"hub/{cache}/refs/main", revision.encode())
        for name in files:
            suffix = f"{cache}/snapshots/{revision}/{name}"
            add("hub/" + suffix, HUB / suffix, HUB / cache)


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT.with_suffix(".tmp")
    try:
        with tarfile.open(temporary, "w") as archive:
            pack(archive)
        temporary.replace(OUTPUT)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{OUTPUT} ({OUTPUT.stat().st_size / 2**20:.1f} MiB)")
