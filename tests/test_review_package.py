import subprocess
import sys
from hashlib import sha256
from zipfile import ZipFile

import pytest

from paper import package_review as release


@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("paper/review.html", b'<script id="dataset">private</script>'),
        ("paper/results.json", b'{"private":"new run"}'),
        ("docs/notes.md", b"contact person@example.org"),
        ("app.py", b"sk-or-v1-test"),
        ("tests/test_other.py", b"pabo"),
    ],
)
def test_reject_private_or_unreviewed_content(path, data):
    with pytest.raises(ValueError):
        release.public_content(path, data)


def test_failure_preserves_existing_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "ROOT", tmp_path)
    folder = tmp_path / "paper/anonymous"
    folder.mkdir(parents=True)
    names = ["../secret", release.README, *release.PUBLIC_DATA]
    (folder / "files.txt").write_text("\n".join(names))
    output = tmp_path / "review.zip"
    output.write_bytes(b"existing")
    with pytest.raises(ValueError, match="Invalid release path"):
        release.build(output)
    assert output.read_bytes() == b"existing"


def test_review_package_is_current_and_replays_offline(tmp_path):
    output = tmp_path / "review.zip"
    release.build(output)
    with ZipFile(output) as archive, ZipFile(release.ROOT / "paper/anonymous-review.zip") as saved:
        assert archive.namelist() == saved.namelist()
        entries = archive.namelist()[:-1]
        assert entries == sorted(set(entries))
        assert not set(entries).intersection(
            {".env", "paper/package_review.py", "paper/main.tex", "paper/main.pdf"}
        )
        assert all(not name.startswith(("data/", ".git/", "archive/")) for name in entries)
        assert archive.read("README.md") == (release.ROOT / release.README).read_bytes()
        for name in ("annotator/app.py", "tests/test_annotator.py"):
            assert b"reviewer_a" in archive.read(name)
        manifest = "".join(f"{sha256(archive.read(n)).hexdigest()}  {n}\n" for n in entries)
        assert manifest.encode() == archive.read("MANIFEST.sha256") == saved.read("MANIFEST.sha256")
        for name in entries:
            assert sha256(saved.read(name)).digest() == sha256(archive.read(name)).digest()
            if name.startswith(("evaluation/", "paper/")) or name in {
                "out/causal_graph.json",
                "causal_query.py",
            }:
                archive.extract(name, tmp_path)
    command = [sys.executable, "-S", "-m", "paper.evaluation"]
    assert subprocess.check_output(command, cwd=tmp_path) == subprocess.check_output(
        command, cwd=release.ROOT
    )
