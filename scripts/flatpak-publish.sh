#!/usr/bin/env bash
# Build the signed Krotri Flatpak remote.
#
#   flatpak-publish.sh BUNDLES_DIR OUT_DIR
#
# Env: BASE_URL (https://apps.krotri.com), GPG_HOMEDIR, GPG_KEY_ID.
#
# The live remote is mirrored first, so every app keeps its published commit and only changed
# bundles get a new one. Bundles are compared by ContentChecksum (the tree, not the timestamp):
# an unchanged bundle never makes users download an "update". The mirror is checked against our
# own key, and a live remote that cannot be read (anything but 200 or 404) fails the run instead
# of silently starting from empty.
set -euo pipefail

bundles=$1
out=$2
: "${BASE_URL:?}" "${GPG_HOMEDIR:?}" "${GPG_KEY_ID:?}"

repo="$out/repo"
mkdir -p "$out"
ostree init --repo="$repo" --mode=archive

pubkey="$out/key.gpg"
gpg --homedir "$GPG_HOMEDIR" --export "$GPG_KEY_ID" >"$pubkey"
[ -s "$pubkey" ] || { echo "no public key for $GPG_KEY_ID" >&2; exit 1; }

status=$(curl -sS -o /dev/null -w '%{http_code}' "$BASE_URL/flatpak/repo/config" || true)
case "$status" in
  200)
    ostree remote add --repo="$repo" --gpg-import="$pubkey" \
      --set=gpg-verify=true --set=gpg-verify-summary=true live "$BASE_URL/flatpak/repo"
    ostree pull --repo="$repo" --mirror --depth=1 live
    ostree remote delete --repo="$repo" live
    ;;
  404) echo "No live remote yet; starting a new one." ;;
  *)
    # The very first publish has no site and so no HTTPS certificate yet; only an explicit,
    # hand-started FIRST_PUBLISH=1 run may start empty then.
    if [[ "${FIRST_PUBLISH:-}" != 1 ]]; then
      echo "Live remote answered $status; refusing to rebuild it from empty." >&2; exit 1
    fi
    echo "Live remote answered $status; FIRST_PUBLISH=1, starting a new one." ;;
esac

content_checksum() {
  ostree show --repo="$1" "$2" 2>/dev/null | awk '/^ContentChecksum:/{print $2; exit}'
}

apps="[]"
count=$(jq length "$bundles/bundles.json")
for i in $(seq 0 $((count - 1))); do
  name=$(jq -r ".[$i].name" "$bundles/bundles.json")
  tag=$(jq -r ".[$i].tag" "$bundles/bundles.json")
  file=$(jq -r ".[$i].file" "$bundles/bundles.json")

  scratch=$(mktemp -d)
  ostree init --repo="$scratch" --mode=archive
  flatpak build-import-bundle --no-update-summary "$scratch" "$bundles/$file" >/dev/null
  ref=$(ostree refs --repo="$scratch" | grep '^app/')
  [ "$(wc -l <<<"$ref")" = 1 ] || { echo "$file: expected one app ref, got: $ref" >&2; exit 1; }

  new=$(content_checksum "$scratch" "$ref")
  old=$(content_checksum "$repo" "$ref" || true)
  if [ "$new" = "$old" ]; then
    echo "$ref: unchanged ($tag)"
  else
    flatpak build-commit-from --src-repo="$scratch" --no-update-summary \
      --gpg-sign="$GPG_KEY_ID" --gpg-homedir="$GPG_HOMEDIR" \
      --subject="$name $tag" "$repo" "$ref"
    echo "$ref: published $tag"
  fi
  rm -rf "$scratch"

  IFS=/ read -r _ app_id _ branch <<<"$ref"
  apps=$(jq --arg n "$name" --arg id "$app_id" --arg b "$branch" \
    '. + [{name: $n, app_id: $id, branch: $b}] | unique' <<<"$apps")
done

flatpak build-update-repo --gpg-sign="$GPG_KEY_ID" --gpg-homedir="$GPG_HOMEDIR" \
  --title="Krotri" --generate-static-deltas --prune --prune-depth=2 "$repo"

key_b64=$(base64 -w0 "$pubkey")
cat >"$out/krotri.flatpakrepo" <<EOF
[Flatpak Repo]
Title=Krotri
Url=$BASE_URL/flatpak/repo/
Homepage=$BASE_URL/
Comment=Krotri apps for Linux
GPGKey=$key_b64
EOF

for row in $(jq -r '.[] | @base64' <<<"$apps"); do
  get() { base64 -d <<<"$row" | jq -r "$1"; }
  cat >"$out/$(get .app_id).flatpakref" <<EOF
[Flatpak Ref]
Name=$(get .app_id)
Branch=$(get .branch)
Title=$(get .name)
Url=$BASE_URL/flatpak/repo/
SuggestRemoteName=krotri
RuntimeRepo=https://dl.flathub.org/repo/flathub.flatpakrepo
IsRuntime=false
GPGKey=$key_b64
EOF
done

echo "$apps" >"$out/apps.json"
