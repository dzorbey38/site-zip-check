"""Offline checks for relative links and assets in static website ZIP exports."""
import argparse
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
import json
import posixpath
import re
import sys
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

MAX_ENTRIES = 50_000
MAX_ZIP = 512 * 1024 * 1024
MAX_HTML = 4 * 1024 * 1024
MAX_TOTAL_HTML = 64 * 1024 * 1024
HTML_EXT = (".html", ".htm")

@dataclass(frozen=True)
class Finding:
    kind: str
    path: str
    line: int
    reference: str

class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.targets = set()
        self.refs = []
        self.base = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.targets.add(attrs["id"])
        if tag == "a" and attrs.get("name"):
            self.targets.add(attrs["name"])
        if tag == "base" and self.base is None and attrs.get("href") is not None:
            self.base = attrs["href"].strip()
        fields = {
            "a": ("href",), "area": ("href",), "link": ("href",),
            "img": ("src",), "script": ("src",), "iframe": ("src",),
            "audio": ("src",), "video": ("src", "poster"),
            "source": ("src",), "track": ("src",), "embed": ("src",),
        }
        line, _ = self.getpos()
        for field in fields.get(tag, ()):
            if attrs.get(field):
                ref = attrs[field].strip()
                if ref:
                    self.refs.append((line, ref))
        if tag in {"img", "source"} and attrs.get("srcset"):
            # Treat comma-separated URL candidates independently, but do not
            # split complex data-URI source sets on commas.
            srcset = attrs["srcset"].strip()
            if "data:" not in srcset.lower():
                for candidate in srcset.split(","):
                    parts = candidate.split()
                    if parts:
                        self.refs.append((line, parts[0]))

    handle_startendtag = handle_starttag

def _index(z):
    infos = z.infolist()
    if len(infos) > MAX_ENTRIES:
        raise ValueError("archive has too many entries")
    files = {}
    dirs = {""}
    for info in infos:
        name = info.filename
        path = name.rstrip("/")
        parts = path.split("/")
        if (not path or name.startswith("/") or "\\" in name
                or any(part in {"", ".", ".."} for part in parts)
                or re.match(r"^[A-Za-z]:", path)):
            raise ValueError("archive contains a non-portable entry path")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
        if info.is_dir():
            dirs.add(path)
        else:
            if path in files:
                raise ValueError("archive contains duplicate file entries")
            files[path] = info
    if dirs.intersection(files):
        raise ValueError("archive uses the same path as a file and directory")
    return files

def _resolve(page, ref, base):
    """Return (local path, fragment, explicit directory) or None for external."""
    try:
        u = urlsplit(ref)
    except ValueError:
        raise ValueError("invalid URL") from None
    if u.scheme or u.netloc or ref.startswith("//"):
        return None
    path, fragment = unquote(u.path), unquote(u.fragment)
    if not path:
        return page if not base else base.rstrip("/"), fragment, bool(base and base.endswith("/"))
    if path.startswith("/"):
        components = []
        path = path.lstrip("/")
    else:
        origin = base if base is not None else page
        directory = origin.rstrip("/") if origin.endswith("/") else posixpath.dirname(origin)
        components = directory.split("/") if directory else []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not components:
                raise ValueError("reference leaves site root")
            components.pop()
        elif "\\" in part or "\x00" in part:
            raise ValueError("invalid URL path")
        else:
            components.append(part)
    return "/".join(components), fragment, path.endswith("/") or path in ("", ".", "..")

def check_archive(path, root=None):
    import os
    if os.path.getsize(path) > MAX_ZIP:
        raise ValueError("ZIP exceeds the 512 MiB input limit")
    findings = []
    with ZipFile(path) as archive:
        all_files = _index(archive)
        if root is None:
            first = {name.split("/")[0] for name in all_files}
            wrapper = next(iter(first)) if len(first) == 1 else None
            root = wrapper if wrapper and f"{wrapper}/index.html" in all_files else ""
        root = root.strip("/")
        if root and any(part in ("", ".", "..") for part in root.split("/")):
            raise ValueError("invalid site root")
        files = {name[len(root)+1:] if root else name: info
                 for name, info in all_files.items() if not root or name.startswith(root + "/")}
        html = {name: info for name, info in files.items() if name.lower().endswith(HTML_EXT)}
        if not html:
            raise ValueError("no HTML pages found in the selected site root")
        if sum(info.file_size for info in html.values()) > MAX_TOTAL_HTML:
            raise ValueError("HTML entries exceed the 64 MiB total limit")
        pages = {}
        for name, info in html.items():
            if info.file_size > MAX_HTML or info.flag_bits & 1:
                findings.append(Finding("unreadable-html", name, 0, name))
                continue
            parser = Page()
            with archive.open(info) as entry:
                html_bytes = entry.read(MAX_HTML + 1)
            if len(html_bytes) > MAX_HTML:
                findings.append(Finding("unreadable-html", name, 0, name))
                continue
            parser.feed(html_bytes.decode("utf-8-sig", errors="replace"))
            parser.close()
            pages[name] = parser
    for name, page in pages.items():
        base = None
        outside = False
        if page.base:
            try:
                location = _resolve(name, page.base, None)
                if location is None:
                    outside = True
                else:
                    base = location[0] + ("/" if location[2] else "")
            except ValueError:
                findings.append(Finding("invalid-base", name, 0, page.base))
                continue
        for line, ref in page.refs:
            try:
                # With an external base, the browser resolves all relative
                # references against that origin, not into this ZIP.
                target = None if outside else _resolve(name, ref, base)
            except ValueError:
                findings.append(Finding("invalid-reference", name, line, ref))
                continue
            if target is None:
                continue
            resolved, fragment, directory = target
            if directory or resolved not in files:
                index = (resolved + "/" if resolved else "") + "index.html"
                if index in files:
                    resolved = index
                elif directory:
                    findings.append(Finding("missing-target", name, line, ref))
                    continue
            if resolved not in files:
                findings.append(Finding("missing-target", name, line, ref))
            elif fragment and not fragment.startswith(":~:") and resolved in pages and fragment not in pages[resolved].targets:
                findings.append(Finding("missing-anchor", name, line, ref))
    return len(pages), sorted(set(findings), key=lambda x: (x.path, x.line, x.kind, x.reference))

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", help="ZIP export to check")
    p.add_argument("--root", help="directory inside ZIP to treat as the deployed site root")
    p.add_argument("--json", action="store_true", help="output JSON instead of text")
    args = p.parse_args(argv)
    try:
        pages, findings = check_archive(args.archive, args.root)
    except (OSError, ValueError, BadZipFile, RuntimeError, NotImplementedError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=True))
        else:
            print(f"Cannot check ZIP: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"pages_checked": pages, "findings": [asdict(x) for x in findings]}, ensure_ascii=True))
    else:
        for x in findings:
            print(f"{x.path!r}:{x.line}: {x.kind}: {x.reference!r}")
        print(f"Checked {pages} HTML page(s); {len(findings)} finding(s).")
    return int(bool(findings))

if __name__ == "__main__":
    sys.exit(main())
