#!/usr/bin/env bash
# Network check of the Discover shelf: every recommended skill installs through the real market pipeline from the commit
# its manifest entry pins (fetched with git, and as GitHub's commit archive when git is off PATH), scans clean and
# carries the license the entry states. It fetches outside repositories, so the default suite leaves it out (e2e
# marker); recommended-skills-pins.yml runs it on a schedule and whenever what it reads changes.
set -euo pipefail

SERVER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${SERVER_ROOT}"

# shellcheck source=lib_harness_deps.sh
source "${SERVER_ROOT}/scripts/ci/lib_harness_deps.sh"

myrm_ci_install_server_deps --reuse-venv

# -m e2e replaces the marker filter that the pyproject addopts apply, which leaves the e2e tests out.
"${SERVER_ROOT}/.venv/bin/python" -m pytest -n0 -m e2e --tb=short -q \
  tests/integration/skills/test_recommended_skills_pinned_install.py

echo "OK: recommended skills pins"
