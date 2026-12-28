import json
import re
import sys
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import krotri_apps as k  # noqa: E402

SHA = "a" * 64


def rel(tag, when, names, draft=False, pre=False, digest=True):
    return {
        "tag_name": tag, "published_at": when, "draft": draft, "prerelease": pre,
        "assets": [{"name": n, "browser_download_url": f"https://x/{n}",
                    "digest": f"sha256:{SHA}" if digest else None} for n in names],
    }


class ConfigTest(unittest.TestCase):
    def test_repo_config_is_valid(self):
        cfg = k.load_config(ROOT / "apps.toml")
        self.assertTrue(cfg.android and cfg.linux)
        self.assertEqual(cfg.base_url, "https://apps.krotri.com")

    def base(self, **android):
        entry = {"name": "A", "repo": "o/r", "asset": "^a\\.apk$", **android}
        return {"site": {"base_url": "https://e.com", "keep_releases": 2}, "android": [entry]}

    def test_rejects_unanchored_asset(self):
        with self.assertRaises(k.ConfigError):
            k.parse_config(self.base(asset="a.apk"))

    def test_rejects_bad_signer(self):
        with self.assertRaises(k.ConfigError):
            k.parse_config(self.base(signer="AB:CD", id="org.x.app"))

    def test_rejects_bad_package_id(self):
        with self.assertRaises(k.ConfigError):
            k.parse_config(self.base(signer=SHA, id="org/x"))

    def test_signer_and_id_go_together(self):
        for half in ({"signer": SHA}, {"id": "org.x.app"}):
            with self.assertRaises(k.ConfigError):
                k.parse_config(self.base(**half))
        app = k.parse_config(self.base(signer=SHA, id="org.x.app")).android[0]
        self.assertEqual((app.signer, app.app_id), (SHA, "org.x.app"))

    def test_rejects_signer_on_linux(self):
        data = {"site": {"base_url": "https://e.com", "keep_releases": 1},
                "linux": [{"name": "L", "repo": "o/l", "asset": "^l$", "signer": SHA}]}
        with self.assertRaises(k.ConfigError):
            k.parse_config(data)

    def test_rejects_duplicate_repo(self):
        data = self.base()
        data["android"].append(dict(data["android"][0]))
        with self.assertRaises(k.ConfigError):
            k.parse_config(data)

    def test_rejects_http_base_url(self):
        data = self.base()
        data["site"]["base_url"] = "http://e.com"
        with self.assertRaises(k.ConfigError):
            k.parse_config(data)


class PickAssetsTest(unittest.TestCase):
    pat = re.compile(r"^app-v[0-9.]+-fdroid\.apk$")

    def test_newest_first_skips_drafts_prereleases_and_unmatched(self):
        releases = [
            rel("v1", "2026-01-01", ["app-v1-fdroid.apk"]),
            rel("v4", "2026-04-01", ["app-v4-fdroid.apk"], draft=True),
            rel("v3", "2026-03-01", ["app-v3-fdroid.apk"], pre=True),
            rel("v2", "2026-02-01", ["app-v2-fdroid.apk", "app-v2-github.apk"]),
            rel("v2b", "2026-02-15", ["notes.txt"]),
        ]
        got = k.pick_assets(releases, self.pat, 5)
        self.assertEqual([a.tag for a in got], ["v2", "v1"])
        self.assertEqual(got[0].name, "app-v2-fdroid.apk")

    def test_keep_limits_releases_not_assets(self):
        pat = re.compile(r"^b-(x86_64|aarch64)\.flatpak$")
        releases = [rel("v2", "2", ["b-x86_64.flatpak", "b-aarch64.flatpak"]),
                    rel("v1", "1", ["b-x86_64.flatpak"])]
        got = k.pick_assets(releases, pat, 1)
        self.assertEqual({(a.tag, a.name) for a in got},
                         {("v2", "b-x86_64.flatpak"), ("v2", "b-aarch64.flatpak")})

    def test_missing_digest_fails(self):
        with self.assertRaises(RuntimeError):
            k.pick_assets([rel("v1", "1", ["app-v1-fdroid.apk"], digest=False)], self.pat, 1)


class MetadataTest(unittest.TestCase):
    def test_metadata_is_escaped_json(self):
        app = k.App('Krotri "Mail"', "Busnes-app/R", re.compile("^a$"), SHA, "org.x.app")
        meta = json.loads(k.fdroid_metadata(app))
        self.assertEqual(meta["Name"], 'Krotri "Mail"')
        self.assertEqual(meta["SourceCode"], "https://github.com/Busnes-app/R")


class SignerTest(unittest.TestCase):
    def test_parse(self):
        out = ("Signer #1 certificate DN: CN=x\n"
               f"Signer #1 certificate SHA-256 digest: {SHA}\n"
               "Signer #1 certificate SHA-1 digest: " + "b" * 40 + "\n")
        self.assertEqual(k.parse_signers(out), {SHA})


class SiteTest(unittest.TestCase):
    index = {"packages": {"org.x.app": {
        "metadata": {"name": {"en-US": "X <App>"}},
        "versions": {"h1": {"manifest": {"versionCode": 2, "versionName": "1.1"}},
                     "h2": {"manifest": {"versionCode": 1, "versionName": "1.0"}}},
    }}}

    def test_obtainium_link_round_trips(self):
        link = k.obtainium_link("https://e.com/fdroid/repo", "org.x.app", "X")
        app = json.loads(urllib.parse.unquote(link.removeprefix("obtainium://app/")))
        self.assertEqual(app["url"], "https://e.com/fdroid/repo?appId=org.x.app")
        self.assertEqual(app["overrideSource"], "FDroidRepo")
        self.assertEqual(json.loads(app["additionalSettings"]), {"appIdOrName": "org.x.app"})

    def test_render_escapes_and_lists_latest(self):
        page = k.render_html("https://e.com", self.index, "F" * 64,
                             [{"name": "L", "app_id": "org.l.App"}])
        self.assertIn("X &lt;App&gt;", page)
        self.assertNotIn("X <App>", page)
        self.assertIn('<span class="v">1.1</span>', page)
        self.assertIn("flatpak/org.l.App.flatpakref", page)
        self.assertIn("https://e.com/fdroid/repo?fingerprint=" + "F" * 64, page)

    def test_render_empty(self):
        page = k.render_html("https://e.com", {}, "F" * 64, [])
        self.assertEqual(page.count("No apps published yet."), 2)


if __name__ == "__main__":
    unittest.main()
