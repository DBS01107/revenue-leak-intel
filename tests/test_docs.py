import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS = [
    ROOT / "README.md",
    ROOT / "CONTRIBUTING.md",
    *sorted((ROOT / "docs").glob("*.md")),
    ROOT / "web" / "README.md",
]
LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
MODULE = re.compile(r"python -m (atlas(?:\.\w+)+)")


def test_documentation_files_exist() -> None:
    for path in DOCS:
        assert path.is_file(), path


def test_relative_links_resolve() -> None:
    for doc in DOCS:
        for target in LINK.findall(doc.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            assert (doc.parent / target).exists(), f"{doc.name}: broken link {target}"


def test_documented_commands_point_at_real_modules() -> None:
    src = ROOT / "src"
    for doc in DOCS:
        for dotted in set(MODULE.findall(doc.read_text(encoding="utf-8"))):
            base = src.joinpath(*dotted.split("."))
            found = base.with_suffix(".py").is_file() or (base / "__main__.py").is_file()
            assert found, f"{doc.name}: `python -m {dotted}` does not exist"
