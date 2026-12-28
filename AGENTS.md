# krotri-apps

## Purpose

- Publishes `https://apps.krotri.com`: one F-Droid repository (also the Obtainium source) for the
  Krotri Android apps and one signed Flatpak remote for the Linux apps.

## Ownership

- Owns `apps.toml`, the publish pipeline, the landing page and the two repository signing keys.
- App builds, APK/bundle signing and release creation stay in each app repository.

## Local Contracts

- Android: only the Krotri F-Droid flavour (owner 10 Dec 2026: Krotri builds on our own F-Droid
  repo; the main F-Droid repo carries the Ky build and is not published here).
- Every Android app needs a pinned `signer` and `id` before it is published; never relax the
  check to trust-on-first-use.
- Never publish drafts or pre-releases.
- The Flatpak remote is rebuilt on top of a mirror of the live one; a run that cannot read the
  live remote must fail, not start empty. Only a hand-started run with the `first_publish`
  input (before the site and its certificate exist) may start empty.
- Keys live only in the `publish` environment and the owner's offline backup. Rotating either key
  breaks every installed client.
- Hosting: GitHub Pages with the custom domain `apps.krotri.com` (DNS CNAME to
  `busnes-app.github.io`). The base URL is baked into client configs; do not move it.

## Work Guidance

- Adding an app is an `apps.toml` change only; see README.

## Verification

- `python3 -m unittest discover -s tests` and `shellcheck scripts/*.sh` (CI runs both).

## Child DOX Index

- None.
