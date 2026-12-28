# Krotri apps

One place to install every Krotri app outside the stores, served at **https://apps.krotri.com**:

- **Android:** an F-Droid repository at `https://apps.krotri.com/fdroid/repo`, with the Krotri
  F-Droid build (Google-free, UnifiedPush) of each app. Obtainium uses the same repository.
- **Linux:** a signed Flatpak remote, `https://apps.krotri.com/flatpak/krotri.flatpakrepo`.
  Runtimes come from Flathub.

Nothing is built here. A scheduled workflow collects the apps' published GitHub releases, checks
them, signs the repository indexes with this repository's keys and deploys to GitHub Pages.

## Adding an app

Edit [`apps.toml`](apps.toml):

- **Android:** add the name, repository and asset regex. After the app's first release, check the
  APK by hand and pin `id` and `signer`:

  ```sh
  apksigner verify --print-certs app.apk   # signer: "certificate SHA-256 digest"
  aapt2 dump packagename app.apk           # id
  ```

  Until both are pinned the app is skipped (and named in the run summary).
- **Linux:** add the name, repository and a regex that matches the release's `.flatpak` bundles.

## How a run works

[`publish.yml`](.github/workflows/publish.yml) runs every 3 hours, on manual dispatch and on push
to `main`:

1. `scripts/krotri_apps.py fetch-android` downloads the matching APK of the last 3 published
   releases of each pinned app, checks GitHub's sha256 digest, the signing certificate and the
   package id, and writes F-Droid metadata from `apps.toml`.
2. `fdroid update` builds and signs the F-Droid indexes (v0, v1 and v2).
3. `scripts/krotri_apps.py fetch-linux` downloads the latest release's bundles.
4. `scripts/flatpak-publish.sh` mirrors the live remote, re-signs only bundles whose content
   changed, and regenerates the summary, appstream and static deltas. If the live remote can't
   be read, the run fails instead of starting empty; the very first publish (no site, so no
   HTTPS certificate yet) is started by hand with **Run workflow → first_publish**.
5. The landing page is rendered and the site is deployed to Pages.

Drafts and pre-releases are never published.

## Keys and settings

Environment `publish` (main branch only):

| Name | Kind | What |
| --- | --- | --- |
| `FDROID_KEYSTORE_B64` | secret | base64 PKCS12 keystore, alias `krotri-apps` |
| `FDROID_KEYSTORE_PASS` | secret | its store and key password |
| `FLATPAK_GPG_KEY` | secret | ASCII-armoured GPG private key |
| `FLATPAK_GPG_KEY_ID` | variable | that key's fingerprint |

Clients pin both keys on first use. Losing either means every user has to remove and re-add the
repository, so the keys have an offline backup.

## Tests

```sh
python3 -m unittest discover -s tests
shellcheck scripts/*.sh
```

Krotri, built on Ky Technologies.
