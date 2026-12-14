"""Static audit of active user docs, GitHub workflow URLs and website anchors.

Does not require internet and cannot mistake a source tag for a public release.
Historical archived QA documents are intentionally excluded from current claims.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
CURRENT = (
    "README.md", "README.en.md", "НАЧНИ_С_ЭТОГО.md",
    "ИНСТРУКЦИЯ_БЕЗ_PYTHON.md", "TESTING_INSTALLER.md",
    "CONTRIBUTING.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md",
    "docs/Установка-в-общем-доступе.md",
    "docs/Руководство-пользователя.md",
    "docs/Частые-вопросы.md",
    "docs/Публикация.md",
    "docs/Дополнительные-платформы.md",
    "docs/Платформы-и-план.md",
    "docs/Проверка-на-Mac-M4.md",
    "docs/ДЛЯ_ПАПЫ_КАК_ПРОВЕРЯТЬ.md",
    "docs/План-проверки-точности.md",
    "docs/FATHER_ACCEPTANCE_CONTRACT.md",
    "docs/index.html",
)
MD_LINK = re.compile(r"(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)")
HTML_LINK = re.compile(r"""href=["']([^"']+)["']""")
PAGE_ID = re.compile(r"""id=["']([^"']+)["']""")
ASSET_LITERAL = re.compile(
    r"/releases/download/v[0-9][A-Za-z0-9._-]+/", re.IGNORECASE
)


def check_link(file: Path, url: str, page_ids: set[str]) -> str | None:
    raw = url.strip().strip("<>")
    if not raw:
        return "Empty link"
    if raw.startswith("mailto:") or raw.startswith("tel:"):
        return None
    if raw.startswith("#"):
        anchor = unquote(raw[1:])
        if file.suffix == ".html" and anchor not in page_ids:
            return "Missing website anchor: " + anchor
        return None
    split = urlsplit(raw)
    if split.scheme and split.scheme not in ("http", "https"):
        return "Unsupported URL scheme: " + split.scheme
    if split.scheme:
        if split.scheme != "https":
            return "Non-HTTPS link: " + raw
        if split.netloc.lower() in ("github.com", "www.github.com"):
            prefix = "kus142kus/AudiobookQC/"
            path = unquote(split.path).lstrip("/")
            if path.startswith(prefix):
                suffix = path[len(prefix):]
                if suffix.startswith("actions/workflows/"):
                    target = ROOT / ".github/workflows" / suffix.removeprefix("actions/workflows/")
                    if not target.is_file():
                        return "Workflow no longer exists: " + suffix
                elif suffix.startswith("blob/main/"):
                    target = ROOT / suffix.removeprefix("blob/main/")
                    if not target.is_file():
                        return "GitHub blob no longer exists: " + suffix
                elif suffix.startswith("tree/main/"):
                    target = ROOT / suffix.removeprefix("tree/main/")
                    if not target.is_dir():
                        return "GitHub source directory no longer exists: " + suffix
        return None
    name = unquote(split.path)
    if not name:
        return None
    if name.startswith("/"):
        return "Absolute local path forbidden: " + name
    full = (file.parent / name).resolve()
    if not full.is_relative_to(ROOT):
        return "Link escapes repository: " + name
    if not full.exists():
        return "Missing internal target: " + name
    return None


def audit() -> list[str]:
    errors: list[str] = []
    for relative in CURRENT:
        file = ROOT / relative
        if not file.is_file():
            errors.append(relative + ": missing active document")
            continue
        data = file.read_text(encoding="utf-8-sig")
        page_ids = set(PAGE_ID.findall(data)) if file.suffix == ".html" else set()
        urls = HTML_LINK.findall(data) if file.suffix == ".html" else MD_LINK.findall(data)
        for link in urls:
            error = check_link(file, link, page_ids)
            if error:
                errors.append(f"{relative}: {error} ({link})")
        if ASSET_LITERAL.search(data):
            errors.append(f"{relative}: hard-coded release binary URL; may be unavailable")
        if relative in ("README.md", "README.en.md", "docs/index.html"):
            if not all(token in data for token in ("AudiobookQC", "github.com/kus142kus/AudiobookQC")):
                errors.append(relative + ": missing canonical project/release identity")
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.parse_args()
    errors = audit()
    if errors:
        for error in errors:
            print("AQC_DOCUMENTATION_LINK_ERROR", error)
        raise SystemExit(1)
    print("AQC_CURRENT_DOCUMENTATION_LINKS_OK", len(CURRENT))


if __name__ == "__main__":
    main()
