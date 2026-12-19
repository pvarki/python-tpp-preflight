# tpp-preflight

A developer tool that replays, on one machine, how the TAK.gov Third-Party Pipeline (TPP) builds an ATAK plugin, so
that a submission's build problems show up locally instead of after a TPP round trip. README.md says what it does and
what it cannot do; docs/ci.md covers the shared CI.

## Commands

- Setup: `uv sync`, then `prek install --hook-type pre-commit --hook-type commit-msg` once per clone. The pyrefly hook
  runs the project's own pyrefly, so commit inside the environment: `uv run git commit`.
- Tests: `uv run pytest` (coverage floor 80%, branches included).
- Types: `uv run mypy src tests` (strict); the pre-commit hook runs pyrefly.
- Check a plugin for missing POM trust lines and Fortify's known false positives, without a build:
  `uv run tpp-check <checkout>` (README.md).
- Add what TPP's SBOM step verifies to a plugin's `gradle/verification-metadata.xml`, then check that the step passes:
  `uv run tpp-sbom-trust <checkout> [lines]` (README.md). It runs the plugin's own Gradle build.
- Add the user manual to TPP source zips: `uv run tpp-manual <zip>...` (README.md). The template is
  `src/tpp_preflight/manual_template/`: a change to one of its files updates `SHA256SUMS` there in the same commit.
- CI action that adds the manual to a release's zips: `.github/actions/tpp-manual` (docs/ci.md, The user manual).
- Read TPP's result zips (build, signer, Fortify, dependency-check): `uv run tpp-result <zip>...` (README.md).
- Attach TPP's signed APKs to their release: `uv run tpp-upload --dry-run <TPP download>...` (it only plans; README.md).
- CI action: `action.yml` (docs/ci.md). Each ATAK line's SDK comes from the line's private package
  `ghcr.io/<owner>/atak-civ-sdk-<line>:<release>`, and `atak-sdks.sha256` pins each file's sha256: the six `SDK_FILES` per
  release, one release per ATAK line, which `tests/test_atak_sdks.py` checks. For a new SDK release, add its pins
  first, then publish it (docs/ci.md). Only the action's first step holds the token.
- Shared workflows: `.github/workflows/signed_build.yml` and `vulnerabilities.yml` (`on: workflow_call`, docs/ci.md)
  run on the calling plugin, with its checkout and its token. Test a workflow change with `shellcheck` on the PATH:
  actionlint skips it when it is missing, and CI has it.
- Lint and format: `prek run --all-files`.
- Version bump, once per PR, last: `bump-my-version bump patch|minor|major`, then `uv lock`.

## Rules

- The ATAK SDK may not be redistributed. The fake TAK repository is built from the developer's own SDK on each run, in
  the gitignored `work/` folder; the `no-sdk-files` hook refuses SDK files, archives, keystores and certificates. In CI
  the SDK comes from a private package and sits only on the runner until the replay ends: never in git, a cache, an
  artifact or a zip.
- The tool never handles a real TAK credential: the replayed build gets a random password, and the run fails if that
  password appears in the build log.
- What TPP does is inferred from its build logs. When a real TPP run disagrees with the replay, the replay changes.
- Runtime code uses the standard library only; the tools it starts (git, Gradle, openssl, the JDK's keytool, Typst,
  aapt2, gh) are named
  in README.md.
