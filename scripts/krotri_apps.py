#!/usr/bin/env python3
"""Collect Krotri app releases and render the apps.krotri.com landing page.

Subcommands:
  fetch-android OUT   download the pinned Krotri F-Droid APKs into OUT/repo, metadata into OUT/metadata
  fetch-linux OUT     download the latest Flatpak bundles into OUT and write OUT/bundles.json
  render-site ...     write the landing page from the F-Droid index and the bundle list

Only the standard library is used. GitHub is read with GITHUB_TOKEN when it is set.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API = "https://api.github.com"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
APP_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")


@dataclass(frozen=True)
class App:
    name: str
    repo: str
    asset: re.Pattern[str]
    signer: str | None = None
    app_id: str | None = None


@dataclass(frozen=True)
class Config:
    base_url: str
    keep_releases: int
    android: tuple[App, ...]
    linux: tuple[App, ...]


@dataclass(frozen=True)
class Asset:
    tag: str
    name: str
    url: str
    sha256: str


class ConfigError(ValueError):
    pass


def parse_config(data: dict) -> Config:
    """Validate apps.toml. This is the boundary: everything after it trusts the types."""
    site = data.get("site", {})
    base_url = site.get("base_url", "")
    if not base_url.startswith("https://") or base_url.endswith("/"):
        raise ConfigError("site.base_url must be https:// without a trailing slash")
    keep = site.get("keep_releases")
    if not isinstance(keep, int) or not 1 <= keep <= 10:
        raise ConfigError("site.keep_releases must be an integer from 1 to 10")

    def apps(kind: str, signed: bool) -> tuple[App, ...]:
        out = []
        for entry in data.get(kind, []):
            name, repo, asset = entry.get("name"), entry.get("repo"), entry.get("asset")
            if not name or not isinstance(repo, str) or not REPO_RE.match(repo):
                raise ConfigError(f"{kind}: bad name or repo in {entry!r}")
            if not isinstance(asset, str) or not asset.startswith("^") or not asset.endswith("$"):
                raise ConfigError(f"{kind} {name}: asset must be an anchored regex")
            signer, app_id = entry.get("signer"), entry.get("id")
            if (signer is not None or app_id is not None) and not signed:
                raise ConfigError(f"{kind} {name}: signer and id are Android-only")
            if (signer is None) != (app_id is None):
                raise ConfigError(f"{kind} {name}: pin signer and id together")
            if signer is not None and not SHA256_RE.match(signer):
                raise ConfigError(f"{kind} {name}: signer must be a lowercase SHA-256")
            if app_id is not None and not APP_ID_RE.match(app_id):
                raise ConfigError(f"{kind} {name}: bad package id {app_id!r}")
            out.append(App(name, repo, re.compile(asset), signer, app_id))
        if len({a.repo for a in out}) != len(out):
            raise ConfigError(f"{kind}: a repo is listed twice")
        return tuple(out)

    return Config(base_url, keep, apps("android", True), apps("linux", False))


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        return parse_config(tomllib.load(f))


def pick_assets(releases: list[dict], pattern: re.Pattern[str], keep: int) -> list[Asset]:
    """Newest-first matching assets from published (non-draft, non-prerelease) releases.

    Takes at most `keep` releases that carry a match; every matching asset of those releases is
    returned (several for multi-architecture bundles). An asset without a GitHub sha256 digest is
    refused, because the digest is how the download is checked.
    """
    published = [r for r in releases if not r.get("draft") and not r.get("prerelease")]
    published.sort(key=lambda r: r.get("published_at") or "", reverse=True)
    picked: list[Asset] = []
    taken = 0
    for rel in published:
        matches = [a for a in rel.get("assets", []) if pattern.match(a.get("name", ""))]
        if not matches:
            continue
        for a in matches:
            digest = a.get("digest") or ""
            if not digest.startswith("sha256:") or not SHA256_RE.match(digest[7:]):
                raise RuntimeError(f"{rel['tag_name']}/{a['name']}: no sha256 digest from GitHub")
            picked.append(Asset(rel["tag_name"], a["name"], a["browser_download_url"], digest[7:]))
        taken += 1
        if taken == keep:
            break
    return picked


def parse_signers(apksigner_output: str) -> set[str]:
    """Signer certificate SHA-256 digests from `apksigner verify --print-certs`."""
    return set(re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", apksigner_output))


def fdroid_metadata(app: App) -> str:
    """fdroidserver metadata for one app. JSON is valid YAML, and it escapes every value."""
    url = f"https://github.com/{app.repo}"
    meta = {
        "Name": app.name,
        "AuthorName": "Krotri",
        "WebSite": "https://krotri.com",
        "SourceCode": url,
        "IssueTracker": f"{url}/issues",
        "Changelog": f"{url}/releases",
    }
    return json.dumps(meta, indent=2) + "\n"


def obtainium_link(repo_url: str, app_id: str, name: str) -> str:
    """An Obtainium deep link that tracks one app in our F-Droid repository."""
    app = {
        "id": app_id,
        "url": f"{repo_url}?appId={app_id}",
        "author": "Krotri",
        "name": name,
        "preferredApkIndex": 0,
        "additionalSettings": json.dumps({"appIdOrName": app_id}),
        "overrideSource": "FDroidRepo",
    }
    return "obtainium://app/" + urllib.parse.quote(json.dumps(app, separators=(",", ":")), safe="")


def localized(value: object) -> str:
    if isinstance(value, dict):
        return str(value.get("en-US") or next(iter(value.values()), ""))
    return str(value or "")


def render_html(base_url: str, fdroid_index: dict, fingerprint: str, flatpaks: list[dict]) -> str:
    repo_url = f"{base_url}/fdroid/repo"
    add_url = f"{repo_url}?fingerprint={fingerprint}"
    e = html.escape
    rows = []
    for app_id, pkg in sorted(fdroid_index.get("packages", {}).items()):
        name = localized(pkg.get("metadata", {}).get("name")) or app_id
        versions = pkg.get("versions", {}).values()
        latest = max(versions, key=lambda v: v["manifest"]["versionCode"], default=None)
        version = latest["manifest"]["versionName"] if latest else ""
        rows.append(
            f'<li><strong>{e(name)}</strong> <span class="v">{e(version)}</span> '
            f'<code>{e(app_id)}</code> '
            f'<a href="{e(obtainium_link(repo_url, app_id, name))}">Add to Obtainium</a></li>'
        )
    flat = []
    for b in sorted({(b["name"], b["app_id"]) for b in flatpaks}):
        flat.append(
            f'<li><strong>{e(b[0])}</strong> <code>{e(b[1])}</code> '
            f'<a href="flatpak/{e(b[1])}.flatpakref">Install</a></li>'
        )
    android_list = "\n".join(rows) or "<li>No apps published yet.</li>"
    linux_list = "\n".join(flat) or "<li>No apps published yet.</li>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Krotri apps</title>
<style>
:root {{ --bg: #faf8fb; --fg: #1f1a24; --muted: #5d5466; --accent: #6b3f87; --card: #fff; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg: #17131b; --fg: #eee8f2; --muted: #b3a9bb; --accent: #cfa8e8; --card: #221c28; }}
}}
body {{ margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.5 system-ui, sans-serif; }}
main {{ max-width: 46rem; margin: 0 auto; padding: 2rem 16px; }}
h1, h2 {{ line-height: 1.2; }}
a {{ color: var(--accent); }}
section {{ background: var(--card); border-radius: 12px; padding: 1rem 1.25rem; margin: 1.5rem 0; }}
code, pre {{ font-size: .9em; overflow-wrap: anywhere; }}
pre {{ white-space: pre-wrap; }}
ul {{ padding-left: 1.2rem; }}
.v, footer {{ color: var(--muted); }}
</style>
</head>
<body>
<main>
<h1>Krotri apps</h1>
<p>Our Android and Linux apps, built from source on GitHub and signed by us. No Google services.</p>
<section>
<h2>Android: F-Droid and Obtainium</h2>
<p>In F-Droid (or Neo Store, Droid-ify), add this repository:</p>
<pre><a href="{e(add_url)}">{e(add_url)}</a></pre>
<p>Fingerprint: <code>{e(fingerprint)}</code></p>
<p>In Obtainium, use the links below, or add each app with source
"F-Droid Third-Party Repo" and the URL <code>{e(repo_url)}</code>.</p>
<ul>
{android_list}
</ul>
</section>
<section>
<h2>Linux: Flatpak</h2>
<p>Add the remote once; runtimes come from Flathub.</p>
<pre>flatpak remote-add --if-not-exists krotri {e(base_url)}/flatpak/krotri.flatpakrepo</pre>
<ul>
{linux_list}
</ul>
</section>
<footer>Krotri, built on Ky Technologies.</footer>
</main>
</body>
</html>
"""


# --- GitHub I/O --------------------------------------------------------------------------------


def _request(url: str, accept: str = "application/vnd.github+json") -> urllib.request.Request:
    headers = {"Accept": accept, "User-Agent": "krotri-apps", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and urllib.parse.urlparse(url).hostname == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def list_releases(repo: str) -> list[dict]:
    with urllib.request.urlopen(_request(f"{API}/repos/{repo}/releases?per_page=30"), timeout=60) as r:
        return json.load(r)


def download(asset: Asset, dest: Path) -> None:
    h = hashlib.sha256()
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(_request(asset.url, "application/octet-stream"), timeout=600) as r, tmp.open("wb") as f:
        while chunk := r.read(1 << 20):
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != asset.sha256:
        tmp.unlink()
        raise RuntimeError(f"{asset.tag}/{asset.name}: sha256 mismatch")
    tmp.rename(dest)


def apksigner() -> Path:
    tool = os.environ.get("APKSIGNER") or shutil.which("apksigner")
    if not tool:
        raise RuntimeError("apksigner not found; set APKSIGNER")
    return Path(tool)


def apk_signers(apk: Path) -> set[str]:
    out = subprocess.run([str(apksigner()), "verify", "--print-certs", str(apk)], check=True,
                         capture_output=True, text=True).stdout
    return parse_signers(out)


def apk_package(apk: Path) -> str:
    """Package name via aapt2, which ships in the same build-tools directory as apksigner."""
    aapt2 = apksigner().resolve().parent / "aapt2"
    out = subprocess.run([str(aapt2), "dump", "packagename", str(apk)], check=True,
                         capture_output=True, text=True).stdout
    return out.strip()


def summary(lines: list[str]) -> None:
    text = "\n".join(lines) + "\n"
    print(text, end="")
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as f:
            f.write(text)


def cmd_fetch_android(cfg: Config, out: Path) -> None:
    """Download into OUT/repo and write OUT/metadata (the fdroidserver layout)."""
    repo, metadata = out / "repo", out / "metadata"
    repo.mkdir(parents=True, exist_ok=True)
    metadata.mkdir(parents=True, exist_ok=True)
    lines = ["## Android", ""]
    for app in cfg.android:
        if app.signer is None:
            lines.append(f"- {app.name}: skipped, no pinned signer and id in apps.toml")
            continue
        assets = pick_assets(list_releases(app.repo), app.asset, cfg.keep_releases)
        if not assets:
            lines.append(f"- {app.name}: no published release with a matching APK")
            continue
        for a in assets:
            dest = repo / a.name
            download(a, dest)
            signers = apk_signers(dest)
            if signers != {app.signer}:
                raise RuntimeError(f"{a.tag}/{a.name}: signed by {sorted(signers)}, expected {app.signer}")
            if (package := apk_package(dest)) != app.app_id:
                raise RuntimeError(f"{a.tag}/{a.name}: package {package}, expected {app.app_id}")
        (metadata / f"{app.app_id}.yml").write_text(fdroid_metadata(app))
        lines.append(f"- {app.name}: " + ", ".join(a.tag for a in assets))
    summary(lines)


def cmd_fetch_linux(cfg: Config, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = ["## Linux", ""]
    bundles = []
    for app in cfg.linux:
        assets = pick_assets(list_releases(app.repo), app.asset, 1)
        if not assets:
            lines.append(f"- {app.name}: no published release with a matching bundle")
            continue
        for a in assets:
            # Several repos may use the same file name; keep them apart.
            dest = out / f"{app.repo.replace('/', '_')}__{a.name}"
            download(a, dest)
            bundles.append({"name": app.name, "repo": app.repo, "tag": a.tag, "file": dest.name})
        lines.append(f"- {app.name}: {assets[0].tag} ({len(assets)} bundle(s))")
    (out / "bundles.json").write_text(json.dumps(bundles, indent=2) + "\n")
    summary(lines)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, default=Path(__file__).resolve().parent.parent / "apps.toml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("fetch-android", "fetch-linux"):
        sub.add_parser(name).add_argument("out", type=Path)
    r = sub.add_parser("render-site")
    r.add_argument("--fdroid-index", type=Path, required=True)
    r.add_argument("--fingerprint", required=True)
    r.add_argument("--flatpaks", type=Path, required=True, help="JSON list of {name, app_id}")
    r.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    if args.cmd == "fetch-android":
        cmd_fetch_android(cfg, args.out)
    elif args.cmd == "fetch-linux":
        cmd_fetch_linux(cfg, args.out)
    elif args.cmd == "render-site":
        page = render_html(cfg.base_url, json.loads(args.fdroid_index.read_text()), args.fingerprint,
                           json.loads(args.flatpaks.read_text()))
        args.out.write_text(page)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
