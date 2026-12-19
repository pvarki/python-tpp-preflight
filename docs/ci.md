# Shared CI for ATAK plugins

What the plugins' CI has in common lives here, so that a fix lands once. A plugin keeps only the trigger, the
permissions and a pin by full commit sha.

- `action.yml` in the root of this repository is a composite GitHub Action. A plugin's pull-request job calls it, and
  it replays TPP's build of the plugin once per ATAK line, with `tpp-preflight`, on a GitHub-hosted runner.
- `.github/actions/tpp-manual` adds the user manual to the release's TPP zips ([The user manual](#the-user-manual)).
- `.github/workflows/signed_build.yml` checks TPP's signed APKs and publishes the release ([Signed build](#signed-build)).
- `.github/workflows/vulnerabilities.yml` scans what the plugin ships and builds with ([Vulnerabilities](#vulnerabilities)).

## What the action does

It runs as two steps, so that the build never runs under a process that was given the token.

1. The first step takes the ATAK lines from its `lines` input; else the first word of each line of the plugin's
   `gradle/atak-lines.txt` (`#` starts a comment); else `LINES` in its `.github/workflows/push_to_main.yml`. For each
   line, it finds the one SDK release
   [`atak-sdks.sha256`](../atak-sdks.sha256) names for it, and pulls that release from the line's package,
   `ghcr.io/<owner>/atak-civ-sdk-<line>:<release>` (such as `atak-civ-sdk-5.6:5.6.0.26`; `<owner>` is the plugin
   repository's owner), with the job's token. It
   copies out the six files the pins name, and nothing else the package holds, and checks each against its pinned
   sha256, so a changed package is refused whatever its digest. It logs out of the registry and ends.
2. The second step has no token in its environment. It gives the build a fresh Android SDK holding only the runner's
   licences, so the Android Gradle Plugin installs the platform and build-tools the build asks for, as on TPP's hosts,
   and JDK 17, as TPP builds. It runs `tpp-preflight` for each line. When one fails, it prints the last 80 lines of that
   line's `build.log` and fails the job. Pass or fail, it then deletes the SDK files and everything the replay built.
   Only the build logs stay, in `$RUNNER_TEMP/tpp-preflight/logs/<line>.log`.

It refuses a runner that is not Linux x86_64, as TPP's is, and a `python3` older than 3.12.

## What a plugin's job needs

```yaml
jobs:
  tpp-preflight:
    # Dependabot's pull requests wait for a manual run, after someone has read the change. A fork's pull request would
    # run its own copy of this file.
    if: >-
      github.event_name == 'workflow_dispatch' ||
      (github.event.pull_request.head.repo.full_name == github.repository &&
       github.event.pull_request.user.login != 'dependabot[bot]')
    runs-on: ubuntu-24.04
    timeout-minutes: 120
    permissions:
      contents: read
      packages: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: pvarki/python-tpp-preflight@<full commit sha> # <version>
```

Pin the action by its full commit sha. Its inputs are all optional:

| Input   | Default               | What it is                                                                        |
| ------- | --------------------- | --------------------------------------------------------------------------------- |
| `path`  | `.`                   | The plugin's checkout.                                                            |
| `lines` | the plugin's lines    | ATAK lines to replay, as `5.6 5.8` or `5.6.0 5.8.0`.                              |
| `token` | `${{ github.token }}` | Reads the SDK package. The default needs `packages: read` on the job (see Setup). |

## The user manual

`.github/actions/tpp-manual` adds the plugin's user manual to each TPP source zip it is given, as `tpp-manual` does
(README.md, Add the user manual). It installs Typst 0.13.1, pinned by sha256, and runs `tpp-manual` with the template
in this repository: no token, no ATAK SDK, and no network after the Typst download. It refuses a runner that is not
Linux x86_64 and a `python3` older than 3.12. A plugin's release workflow makes the zips first, runs the action on
them, and only then uploads them, so no zip reaches the release without its manual:

```yaml
# Make the zips in "$RUNNER_TEMP/tpp" and list their paths, one per line, in the step's built output.
- id: zips
  run: ...
- if: steps.zips.outputs.built != ''
  uses: pvarki/python-tpp-preflight/.github/actions/tpp-manual@<full commit sha> # <version>
  with:
    zips: ${{ steps.zips.outputs.built }}
# Then upload each zip, and the newest line's PDF as <ROOT>-<version>-usermanual.pdf.
- run: ...
```

| Input  | Default | What it is                                                             |
| ------ | ------- | ---------------------------------------------------------------------- |
| `zips` | none    | The TPP source zips, one path per line. Each gets the manual in place. |

## Signed build

`.github/workflows/signed_build.yml` is a reusable workflow. It runs on the calling plugin, with that plugin's tag and
token, once TPP's signed APKs are attached to the release. It checks each APK against the tag: TPP's certificate as its
only signer, the package, the version and the ATAK line, and no debug build. The release must have a TPP zip for each
line the tag lists, in `gradle/atak-lines.txt`, else in `LINES` of `push_to_main.yml`. It removes an APK that fails. Once every
line's APK has passed, it attaches `SHA256SUMS` and makes the release a full release, the latest one unless a newer
version is already out. Until then the release stays a pre-release, and a run that ends short of publishing makes a full
release a pre-release again.

`tpp-upload` attaches the APKs and starts the workflow, by its name in the plugin, `signed_build.yml`:

```yaml
name: Signed build
on:
  workflow_dispatch:
    inputs:
      tag:
        description: The release tag, v<version>, with each line's TPP-signed APK attached
        required: true
permissions: {} # each job opts in
concurrency:
  group: signed-build-${{ inputs.tag }}
jobs:
  signed:
    permissions:
      contents: write # remove a refused APK, attach SHA256SUMS, publish the release
    uses: pvarki/python-tpp-preflight/.github/workflows/signed_build.yml@<full commit sha> # <version>
    with:
      tag: ${{ inputs.tag }}
```

## Vulnerabilities

`.github/workflows/vulnerabilities.yml` is a reusable workflow. It checks two lists of the calling plugin against OSV's
database, which it downloads whole, so no package name leaves the run:

- What the APK ships, `app/gradle.lockfile`. A known vulnerability fails the run, and GitHub mails whoever last changed
  the calling workflow's schedule. An advisory is accepted only in the plugin's `osv-scanner.toml`, with an end date and
  a reason.
- What the build runs, `gradle/verification-metadata.xml`. AGP, lint and the compilers bring their own libraries, none
  of them in the APK. Their findings are listed in the run's summary and never fail it.

```yaml
name: Vulnerabilities
on:
  schedule:
    - cron: "17 4 * * *" # daily: advisories arrive without a commit
  pull_request:
    paths:
      - app/gradle.lockfile
      - gradle/verification-metadata.xml
      - osv-scanner.toml
      - .github/workflows/vulnerabilities.yml
  workflow_dispatch:
permissions: {} # each job opts in
jobs:
  osv:
    permissions:
      contents: read
    uses: pvarki/python-tpp-preflight/.github/workflows/vulnerabilities.yml@<full commit sha> # <version>
```

## Changing what is shared

A change here reaches a plugin only when that plugin's pin moves to the new commit, in a pull request of its own. Merge
this repository's pull requests without squashing, because a plugin can pin a branch's commit before the merge.

## Setup, once

### The SDK images

The replay needs six files of each ATAK line's SDK: `atak-gradle-takdev.jar`, `main.jar`, `atak-javadoc.jar`,
`atak.apk`, `proguard-release-keep.txt` and an empty `mapping.txt`, which the SDK download lacks. The action reads them
from a container image you publish yourself, `ghcr.io/<owner>/atak-civ-sdk-<line>:<release>`, holding exactly those
files at `/`. The ATAK SDK may not be redistributed: keep each image private, never public, and never put the files in
git, an Actions cache, an artifact or a zip. In the package's settings, under "Manage Actions access", give each plugin
repository the role Read, so that the job's `GITHUB_TOKEN` reads it with `packages: read`.

### A new SDK release

1. Add the release's six lines to `atak-sdks.sha256`, and remove the six of the release it replaces: the file keeps one
   release per ATAK line. Take the hashes from the SDK itself, with `shasum -a 256 ATAK-CIV-<release>-SDK/<file>` in
   the folder that holds it.
2. Publish it as a tag of its line's image, as above. A new line, such as 5.9, gets a new package, which needs the
   access settings above once. The package of a line no plugin builds any more can be deleted.
3. Bump the action's pin in each plugin's workflow.

## Security

- Every workflow in a repository that has access to the package can read the SDK, and so can everyone who can push a
  branch there, since a branch's workflow runs on the branch's own code. Give write access to those repositories only to
  people who may hold the ATAK SDK. That is the boundary. What follows narrows what the job exposes, and does not
  replace it.
- Dependabot's pull requests would run newly bumped third-party actions in a job that can read the SDK, so the job skips
  them. Run it by hand, from the pull request's branch, once someone has read the change. Treat any other app that can
  push to the repository as a person with write access.
- Keep "Run workflows from fork pull requests" off for private repositories at the organisation level (Settings,
  Actions, General), so that no repository can turn it on.
- Keep the package private. Whoever can read it can download the SDK, so grant it only to people who may hold the
  ATAK SDK.
- The first step logs out of the registry and ends before the build starts, and the build's step has no token in its
  environment, so the build cannot read the token there or in Docker's configuration. That does not stop code in the job
  from reaching it: a hosted runner gives the job's user passwordless sudo, which reaches the runner's memory, and the
  SDK is on the runner's disk while the replay runs. That is why write access is limited as above. When the replay ends
  the action deletes the SDK files and everything the replay built, keeping only `logs/`, and the runner is discarded
  after the job.

## Resources

The job runs on the standard `ubuntu-24.04` runner: 2 vCPU, 8 GB of memory and 14 GB of SSD for private repositories.
The replay deletes each line's files but its logs when the line ends (`--clean`), and prints the disk left, so the lines
use the disk one at a time: a plugin with large native libraries filled it on its fourth line when every line's tree and
Gradle home stayed until the end.
If a build runs out of memory, give the plugin's job a larger runner with `runs-on`.
