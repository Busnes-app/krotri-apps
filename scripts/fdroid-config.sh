#!/usr/bin/env bash
# Print the fdroidserver config.yml for the Krotri repository.
#   fdroid-config.sh KEYSTORE_PATH
# Env: BASE_URL, APKSIGNER. The keystore password stays in FDROID_KEYSTORE_PASS and is read by
# fdroidserver at run time ({env: ...}), so it is never written to disk.
set -euo pipefail
: "${BASE_URL:?}" "${APKSIGNER:?}"
cat <<EOF
repo_url: $BASE_URL/fdroid/repo
repo_name: Krotri
repo_icon: krotri.png
repo_description: >-
  Krotri apps for Android, built from source on GitHub and signed by us. Google-free: push
  notifications use UnifiedPush.
archive_older: 0
apksigner: $APKSIGNER
keystore: $1
repo_keyalias: krotri-apps
keystorepass: {env: FDROID_KEYSTORE_PASS}
keypass: {env: FDROID_KEYSTORE_PASS}
EOF
