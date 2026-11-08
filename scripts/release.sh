#!/usr/bin/env bash
# Builds a versioned release image from a clean checkout and saves it with a checksum.
#   scripts/release.sh            -> dist/lantern-<version>-<arch>.tar.gz (+ .sha256)
# Run the quality gates first (README, "Tests"); this script only builds and packages.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -n "$(git status --porcelain)" ]]; then
  echo "The working tree has uncommitted changes; commit or stash them first." >&2
  exit 1
fi
version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' backend/app/__init__.py)"
commit="$(git rev-parse --short=12 HEAD)"
arch="$(docker version --format '{{.Server.Arch}}')"
echo "Building Lantern ${version} (${commit}) for ${arch}"

docker build \
  --build-arg LANTERN_VERSION="${version}" \
  --build-arg LANTERN_BUILD_COMMIT="${commit}" \
  --tag "lantern:${version}" \
  --tag "lantern:${version}-${commit}" \
  .

mkdir -p dist
out="dist/lantern-${version}-${arch}.tar.gz"
docker save "lantern:${version}" "lantern:${version}-${commit}" | gzip -9 > "${out}"
(cd dist && sha256sum "$(basename "${out}")" > "$(basename "${out}").sha256")
echo "Saved ${out}"
echo "Load it elsewhere with: docker load < $(basename "${out}")"
