#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -ne 3 ]]; then
  echo "usage: $0 <repository-url> <commit-sha> <destination>" >&2
  exit 2
fi

repository_url="$1"
commit_sha="$2"
destination="$3"

if [[ ! "$commit_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "commit SHA must be a full 40-character lowercase hex SHA" >&2
  exit 2
fi

rm -rf -- "$destination"
git init -q "$destination"
git -C "$destination" remote add origin "$repository_url"
git -C "$destination" fetch --no-tags --depth=1 origin "$commit_sha"

resolved_sha="$(git -C "$destination" rev-parse FETCH_HEAD)"
if [[ "$resolved_sha" != "$commit_sha" ]]; then
  echo "resolved SHA $resolved_sha does not match requested $commit_sha" >&2
  exit 1
fi

git -C "$destination" checkout --detach --quiet "$commit_sha"
