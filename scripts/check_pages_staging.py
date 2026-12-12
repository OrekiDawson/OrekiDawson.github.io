#!/usr/bin/env python3
"""Validate staged Pages bytes BEFORE git push. No external dependencies."""
from __future__ import annotations

import posixpath
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit


SITE_URL = "https://oreki.net/index.html"
SITE_ORIGIN = ("https", "oreki.net", 443)

# HTML tree construction exits foreign content for these start tags.
FOREIGN_BREAKOUT_TAGS = frozenset("""
    b big blockquote body br center code dd div dl dt em embed
    h1 h2 h3 h4 h5 h6 head hr i img li listing menu meta nobr ol p pre ruby
    s small span strong strike sub sup table tt u ul var
""".split())


class References(HTMLParser):
    html_text_elements = {"textarea", "title"}

    def __init__(self):
        super().__init__()
        self.refs: list[str] = []
        self.base_href: str | None = None
        self.template_depth = 0
        self.namespaces = [("", "html")]

    def exit_foreign_content(self):
        while self.namespaces[-1][1] != "html":
            self.namespaces.pop()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in FOREIGN_BREAKOUT_TAGS or (tag == "font" and values.keys() & {"color", "face", "size"}):
            self.exit_foreign_content()
        namespace = self.namespaces[-1][1]
        if namespace == "html" and tag in self.html_text_elements:
            # RCDATA 内的实体内容对静态资源校验无效，只识别匹配的结束标签。
            self.set_cdata_mode(tag)
            return
        if namespace == "html" and tag in {"svg", "math"}:
            self.namespaces.append((tag, tag))
        elif namespace == "svg" and tag in {"foreignobject", "desc", "title"}:
            self.namespaces.append((tag, "html"))
        elif namespace == "math" and (
            tag in {"mi", "mo", "mn", "ms", "mtext"} or
            (tag == "annotation-xml" and (values.get("encoding") or "").lower() in
             {"text/html", "application/xhtml+xml"})
        ):
            self.namespaces.append((tag, "html"))
        if namespace == "html" and tag == "template":
            self.template_depth += 1
        if (namespace == "html" and tag == "base" and not self.template_depth and
                self.base_href is None and "href" in values):
            self.base_href = values["href"] or ""
        if tag == "link" and values.get("href"):
            self.refs.append(values["href"])
        if tag in {"script", "source", "img"} and values.get("src"):
            self.refs.append(values["src"])

    def handle_endtag(self, tag: str) -> None:
        if tag in {"br", "p"}:
            self.exit_foreign_content()
        elif tag == "template" and self.template_depth and self.namespaces[-1][1] == "html":
            self.template_depth -= 1
        elif tag == self.namespaces[-1][0]:
            self.namespaces.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # HTML 非空模板和文本元素的自闭合标记会被浏览器忽略。
        if (tag == "template" or tag in self.html_text_elements) and self.namespaces[-1][1] == "html":
            self.handle_starttag(tag, attrs)
        else:
            super().handle_startendtag(tag, attrs)


def validate_site(folder: Path) -> list[str]:
    root = folder.resolve()
    errors: list[str] = []
    for name in (".nojekyll", "index.html", "src/main.js", "public/icon.png"):
        if not (root / name).is_file():
            errors.append(f"Missing required file: {name}")
    for name in ("src", "modules", "public"):
        if not (root / name).is_dir():
            errors.append(f"Missing required directory: {name}")
    domain = root / "CNAME"
    if not domain.is_file() or domain.read_text(encoding="utf-8").strip() != "oreki.net":
        errors.append("CNAME must contain only oreki.net")
    index = root / "index.html"
    if not index.is_file():
        return errors
    parser = References()
    parser.feed(index.read_text(encoding="utf-8"))
    try:
        base = urljoin(SITE_URL, parser.base_href or "")
        base_reference = urlsplit(base)
        if base_reference.scheme in {"data", "javascript"}:
            base, base_folder = SITE_URL, "/"
        else:
            base_folder = posixpath.dirname(base_reference.path)
    except ValueError:
        base, base_folder = SITE_URL, "/"
    for url in parser.refs:
        try:
            if url.startswith(("#", "?")):
                continue
            reference = urlsplit(url)
            parsed = urlsplit(urljoin(base, url))
            port = parsed.port if parsed.port is not None else 443
            if (parsed.scheme, parsed.hostname, port) != SITE_ORIGIN:
                if not (reference.scheme or reference.netloc):
                    errors.append(f"Local HTML asset resolves outside the site: {url}")
                continue
            raw_path = reference.path
            if not (reference.scheme or reference.netloc or raw_path.startswith("/")):
                raw_path = posixpath.join(base_folder, raw_path)
            decoded = unquote(raw_path) or "/"
            if decoded.endswith("/"):
                decoded += "index.html"
            target = (root / decoded.lstrip("/")).resolve()
            target.relative_to(root)
        except (ValueError, OSError):
            errors.append(f"Unsafe local asset path: {url}")
            continue
        if not target.is_file():
            errors.append(f"Missing local HTML asset: {url}")
    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: check_pages_staging.py <staged-pages-directory>", file=sys.stderr)
        return 2
    errors = validate_site(Path(sys.argv[1]))
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: Staged Pages deployment has a valid domain, entrypoint and local assets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
