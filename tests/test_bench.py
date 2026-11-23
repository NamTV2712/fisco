from types import SimpleNamespace

from scripts.bench import _source_fingerprint, _zero_based_public_source_pages


def test_source_fingerprint_tracks_dirty_code_but_not_documentation(tmp_path, monkeypatch):
    app = tmp_path / "src" / "application.py"
    documentation = tmp_path / "docs" / "implementation.md"
    app.parent.mkdir()
    documentation.parent.mkdir()
    app.write_text("value = 1\n", encoding="utf-8")
    documentation.write_text("first note\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def run(command, **kwargs):
        if command[1:3] == ["rev-parse", "HEAD"]:
            return SimpleNamespace(stdout="1" * 40)
        assert command[1:3] == ["ls-files", "--cached"]
        return SimpleNamespace(stdout=b"src/application.py\0docs/implementation.md\0")

    monkeypatch.setattr("scripts.bench.subprocess.run", run)
    first, revision = _source_fingerprint()
    documentation.write_text("second note\n", encoding="utf-8")
    after_docs_change, _ = _source_fingerprint()
    assert after_docs_change == first

    app.write_text("value = 2\n", encoding="utf-8")
    after_code_change, _ = _source_fingerprint()
    assert after_code_change != first
    assert revision == "1" * 40


def test_public_source_pages_are_normalized_to_zero_based_physical_indices():
    sources = [
        {"document": "NETFLIX_2017_10K", "page": 45},
        {"document": "NETFLIX_2017_10K", "page": 1},
        {"document": "invalid-zero", "page": 0},
        {"document": "invalid-bool", "page": True},
    ]

    assert _zero_based_public_source_pages(sources) == {
        ("NETFLIX_2017_10K", 44),
        ("NETFLIX_2017_10K", 0),
    }
    assert _zero_based_public_source_pages(None) == set()
