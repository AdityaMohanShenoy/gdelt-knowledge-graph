import re
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
README = "paper/anonymous/README.md"
PUBLIC_DATA = {
    "paper/results.json": "ef973fe868061ae18cd0e5f675776e8bf29e575d4b92f5cfbfcd0042dd5804d8",
    "out/causal_graph.json": "a0fee89b35f31ebadeece4d6ada5c644cae7f9eafca3b84fbeec0d1d59593f2e",
    "out/step2_causal_filtered.parquet": (
        "108cacd0359812c0c9e598ba3ff2b1e2cb509e31f5b657537ef1a586063de445"
    ),
}
ALIASES = {
    "pabo": "reviewer_a",
    "nambi": "reviewer_b",
    "akka": "reviewer_c",
    "shenoy": "reviewer_d",
}
IDENTIFIERS = re.compile(
    r"\b(?:adarsh|pabo|nambi|akka|shenoy)\b|adityamohanshenoy|pabsthegreat|vercel\.app"
    r"|/Users/|sk-or-v1-|BEGIN [A-Z ]*PRIVATE KEY|[\w.+-]+@[\w.-]+\.[a-z]{2,}\b",
    re.IGNORECASE,
)
BLANK = '<script id="dataset" type="application/json">REVIEW_DATA_HERE</script>'


def public_content(name: str, data: bytes) -> bytes:
    if name in PUBLIC_DATA:
        if sha256(data).hexdigest() != PUBLIC_DATA[name]:
            raise ValueError(f"Unrecognized public data: {name}")
        return data
    text = data.decode("utf-8")
    if name == "paper/review.html" and (BLANK not in text or text.count('id="dataset"') != 1):
        raise ValueError("Expected a blank review template")
    if name in {"annotator/app.py", "tests/test_annotator.py"}:
        for alias, neutral in ALIASES.items():
            text = text.replace(f'"{alias}"', f'"{neutral}"')
    if name == "docs/measurements/screening.md":
        text = text.replace("Adarsh's notes", "the project reviewer's notes")
    if IDENTIFIERS.search(text):
        raise ValueError(f"Check identifying or private content in {name}")
    return text.encode("utf-8")


def write_entry(archive: ZipFile, name: str, data: bytes) -> None:
    entry = ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
    archive.writestr(entry, data, compress_type=ZIP_DEFLATED)


def build(output: Path) -> None:
    names = (ROOT / "paper/anonymous/files.txt").read_text(encoding="utf-8").splitlines()
    entries = {"README.md" if name == README else name: name for name in names}
    if (
        len(entries) != len(names)
        or README not in names
        or not PUBLIC_DATA.keys() <= entries.keys()
    ):
        raise ValueError("Duplicate or missing release paths")
    manifest = []
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / output.name
        with ZipFile(staged, "w") as archive:
            for target, source in sorted(entries.items()):
                path = ROOT / source
                if not path.is_relative_to(ROOT) or path.resolve() != path or path == output:
                    raise ValueError(f"Invalid release path: {source}")
                data = public_content(source, path.read_bytes())
                write_entry(archive, target, data)
                manifest.append(f"{sha256(data).hexdigest()}  {target}\n")
            write_entry(archive, "MANIFEST.sha256", "".join(manifest).encode())
        staged.replace(output)


if __name__ == "__main__":
    build(ROOT / "paper/anonymous-review.zip")
