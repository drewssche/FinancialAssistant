"""Bundle the ordered scripts and styles for the app image."""

import gzip
import hashlib
import re
from pathlib import Path


def _bundle(directory: Path, prefix: str, suffix: str, content: bytes) -> Path:
    digest = hashlib.sha256(content).hexdigest()[:20]
    path = directory / f"{prefix}-{digest}.{suffix}"
    path.write_bytes(content)
    path.with_suffix(f".{suffix}.gz").write_bytes(gzip.compress(content, mtime=0))
    return path


def _styles(static: Path) -> Path:
    def inline(match: re.Match) -> str:
        css = (static / "css" / match[1]).read_text(encoding="utf-8")
        # The bundle sits one level above the imported files. Preserve URL resolution.
        return re.sub(r"""(url\(\s*["']?)(?![/"'\s]|[a-zA-Z]+:|#)""", r"\1/static/css/", css)

    css = re.sub(
        r'@import url\("(?:/static/|\./)css/([\w.-]+\.css)(?:\?[^"]*)?"\);',
        inline, (static / "styles.css").read_text(encoding="utf-8"),
    )
    if "@import" in css:
        raise ValueError("Unresolved stylesheet import")
    return _bundle(static, "app-styles", "css", css.encode("utf-8"))


def build(static: Path) -> Path:
    scripts = static / "js"
    manifest = (scripts / "app-manifest.js").read_text()
    sources = re.findall(r'^\s*"(/static/js/[^"]+\.js)",?\s*$', manifest, re.MULTILINE)
    if not sources or sources[-1] != "/static/js/app-init.js" or len(sources) != len(set(sources)):
        raise ValueError("Invalid frontend manifest")
    content = b"\n;\n".join((static / src.removeprefix("/static/")).read_bytes() for src in sources)
    bundle = _bundle(scripts, "app-runtime", "js", content)
    styles = _styles(static)

    index = static / "index.html"
    html, count = re.subn(
        r'<script src="/static/js/app-manifest\.js\?[^"]+"></script>\s*<script src="/static/js/app-bootstrap\.js',
        f'<script data-bundle="/static/js/{bundle.name}" src="/static/js/app-bootstrap.js',
        index.read_text(),
    )
    if count != 1:
        raise ValueError("Frontend entry scripts missing")
    html, count = re.subn(
        r'<link rel="stylesheet" href="/static/styles\.css\?v=([^"]+)" />',
        rf'<link rel="stylesheet" href="/static/{styles.name}?v=\1" />' "\n"
        rf'    <link rel="preload" as="script" href="/static/js/{bundle.name}?v=\1" />',
        html,
    )
    if count != 1:
        raise ValueError("Frontend stylesheet missing")
    index.write_text(html)
    return bundle


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1] / "static")
