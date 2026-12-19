# tpp-preflight

tpp-preflight replays, on your own machine, the build that TAK.gov's Third-Party Pipeline (TPP) runs on an ATAK
plugin's source zip, so a build problem shows up in minutes instead of after a TPP round trip. It also checks a plugin
for what TPP has refused or flagged before, adds the user manual to the source zips, reads the result zips TPP returns
and attaches TPP's signed APKs to the plugin's GitHub release.

It is not a TAK.gov or TAK Product Center tool. What it knows about TPP comes from TPP's build logs and results, and
TPP can change without notice. When a real TPP run disagrees with the replay, the replay is wrong and needs fixing.

| Command          | What it does                                                                          |
| ---------------- | ------------------------------------------------------------------------------------- |
| `tpp-preflight`  | Replays TPP's build of a checkout, or of the zips you submit, once per ATAK line      |
| `tpp-check`      | Finds POMs that need a trust entry, and known Fortify false positives, with no build  |
| `tpp-sbom-trust` | Adds what TPP's SBOM step resolves to the plugin's `gradle/verification-metadata.xml` |
| `tpp-manual`     | Builds the user manual PDF and adds it to each TPP source zip                         |
| `tpp-result`     | Reads the result zips TPP returns                                                     |
| `tpp-upload`     | Attaches TPP's signed APKs to the plugin's GitHub release                             |

Clone the repository, run `uv sync`, and run each command with `uv run` from the checkout. [Requirements](#requirements)
lists what else each command needs.

## Replay a build

```sh
uv run tpp-preflight ../my-plugin \
  --sdk ~/atak-sdk/ATAK-CIV-5.6.0.26-SDK --sdk ~/atak-sdk/ATAK-CIV-5.8.0.10-SDK
```

For each SDK given, it prints one line per ATAK line, `PASS` or `FAIL`, with the reason and the path of the build log.
It exits non-zero if any line fails.

To replay the zips exactly as they go to TPP, for example after `tpp-manual` has added the user manual, give the zips
instead of the checkout. Each zip is replayed with the `--sdk` of its ATAK line, and its sha256 is printed:

```sh
uv run tpp-preflight --zip MyPlugin-1.0.0+261219-atak5.6.zip --sdk ~/atak-sdk/ATAK-CIV-5.6.0.26-SDK
```

### What the replay does

For each ATAK line, the replay:

1. Takes `git archive` of the commit (`--ref`, default `HEAD`; `export-ignore` honoured) with `atakVersion` set to the
   line, as a release workflow zips it. With `--zip`, it takes the zip as it is.
2. Builds a stand-in for TAK's repository from your own SDK: takdev, the SDK's `api` and `javadoc`, and `apk`,
   `coreRules` and `mapping` in each group takdev reads (`release` in TPP's production builds, `sdk`, `odk`). It
   publishes them at one newer patch release only. TAK's repository has had newer releases than the SDK download, and
   not the download's own, so a build pinned to its SDK's release fails here as it does on TPP.
3. Builds a stand-in for TAK's mirror: each POM the plugin's `gradle/verification-metadata.xml` lists that declares
   `<repositories>` or `<pluginRepositories>`, with those removed, as TAK's Artifactory serves them.
4. Serves the stand-in repository over HTTPS on 127.0.0.1 with a throwaway certificate.
5. Writes TPP's settings into the tree's `gradle.properties`: `takrepo.force`, `.snapshot`, `.url`, `.user`, a random
   `.password`, and `takdev.production=true`.
6. Builds with the plugin's Gradle wrapper, a fresh Gradle home and an init script that behaves like TPP's. It puts one
   virtual repository first everywhere (the stand-in, the mirror stand-in, the Gradle Plugin Portal, Google, Central),
   adds it to each project before the project configures, and puts it back into the project's buildscript repositories
   afterwards.
7. Reads the log. The password must not appear in it, no artifact may fail verification, the init script must be able
   to re-add its repository, and the release APK must be built.

### What it cannot do

- TPP's last step reads TAK's real ATAK APK artifact, which no local SDK holds. A replay that builds the APK and then
  stops at takdev's `index is out of range 0..-1` has gone as far as a replay can, and counts as a pass.
- TPP's mirror, Fortify scan, dependency-check and signing are not replayed. The mirror is inferred from what it does
  to POMs: the stand-in strips the same elements, but its bytes differ from Artifactory's, so it shows which POMs need
  trust and not their hashes.

## Check without a build

`tpp-check` takes seconds and needs no SDK and no build. It looks for two things TPP has refused or flagged in plugins
before:

```sh
uv run tpp-check ../my-plugin
```

- Each POM in `gradle/verification-metadata.xml` that TAK's mirror rewrites (step 3 above) and that no
  `<trusted-artifacts>` entry covers. It prints the `<trust>` line to add for that one file, and exits non-zero. It
  reads the upstream POMs from Maven Central, Google Maven and the Gradle Plugin Portal (for the plugin markers), and
  lists a POM found in none of them as `unknown`, to check by hand.
- Known false positives in TPP's Fortify report, in the plugin's `.kt` and `.java` sources: a string constant whose
  name says password, reported as a hard-coded password although it holds a preference key, and a `//` comment that
  says secret (a `pragma: allowlist secret` too), reported as a password in a comment. They are printed as `fortify:`
  hints and do not fail the check.

The replay finds the same POMs by building. `tpp-check` is the quick look before it, or the check to run where no SDK
is at hand.

## Trust TPP's SBOM step

After a successful build, TPP runs a second Gradle step for its SBOM and dependency-check report. A plugin that verifies
its dependencies strictly fails that step, although its APK is built and signed, unless
`gradle/verification-metadata.xml` lists two things the plugin's own build never reads: the classpath of TPP's launcher
build, which applies the CycloneDX Gradle plugin, and the POM of each dependency of the plugin and of its build.

`tpp-sbom-trust` adds them. Run it on the release branch, before the release PR merges:

```sh
uv run tpp-sbom-trust ../my-plugin
uv run tpp-sbom-trust ../my-other-plugin 5.6 5.7 5.8
```

The arguments after the checkout are ATAK lines. Without them it takes the first word of each line of the plugin's
`gradle/atak-lines.txt` (`#` starts a comment), else `LINES` in its `.github/workflows/push_to_main.yml`.

For each line it runs the plugin's own Gradle wrapper with `--write-verification-metadata sha256`:

1. It records the step's look-ups (`sbom.init.gradle`: `cyclonedxBom`, and `sbomBuildscriptPoms` for the build's own
   plugins) on a throwaway `git worktree` of the checkout's `HEAD`, with the checkout's metadata and
   `local.properties`.
2. It records the launcher's classpath in a stand-in build under `--work` that applies `org.cyclonedx.bom` from the
   Gradle Plugin Portal.
3. It adds to the checkout's metadata only the files the metadata does not list yet, each with its sha256 and the
   origin `TPP's SBOM step`. Nothing is trusted by pattern, and nothing already listed changes. Each listed POM that
   TAK's mirror rewrites gets the trust line `tpp-check` asks for, wherever it came from: the launcher's classpath
   comes unchanged from the Gradle Plugin Portal, but Gradle keeps one entry per file, and the look-ups may fetch the
   same POM through the mirror.
4. It runs the launcher and the look-ups again, verifying against the checkout's metadata, and prints
   `TPP's launcher classpath verifies` and `ATAK <line>: TPP's SBOM step verifies`, or Gradle's reason and the log.

Run it again after any dependency change; it adds only what is new. Commit the metadata change in the release PR, and
run `tpp-check`. On Windows it runs the plugin's `gradlew.bat`, or its `gradlew` with Git for Windows' bash when the
plugin has only that.

The hashes are those of the files Gradle downloads on your machine, trusted as any `--write-verification-metadata` run
trusts them. TAK's repository may serve other bytes than upstream, and only a TPP run shows that.

The recordings and the verification each run on their own empty Gradle user home under `--work`, because TPP's
container starts with an empty cache. On a warm cache Gradle reuses the metadata it parsed before, so it never reads or
records the parent POMs and BOMs a cold build fetches: 17 of the 158 classpath artifacts in one plugin's TPP failure.
Each run therefore downloads the Gradle distribution and every dependency twice. Both homes are deleted at the end, and
only your own `gradle.properties` (a JDK path, a proxy) is copied into them.

## Add the user manual

A plugin keeps only its manual's content in git: `docs/user_manual/usermanual.typ` and its images. The layout, title
page and fonts come from OpenDefence's template in `src/tpp_preflight/manual_template/`. The template carries
OpenDefence's logo, which only OpenDefence's own plugins may use (its README.md). `tpp-manual` builds the PDF and adds
it to each TPP source zip as `<root>/app/src/main/assets/usermanual.pdf`, before the zips go to TPP:

```sh
uv run tpp-manual MyPlugin-1.0.0+261219-atak5.6.zip MyPlugin-1.0.0+261219-atak5.8.zip
```

It takes the manual from each zip itself, so the manual matches the submitted source, and fills `plugin-version` and
`platform-version` in `usermanual.typ` from the zip's `pluginVersion` and `atakVersion`. It copies the template's
`formatting.typ`, `od-logo.svg`, `od-title-bg.jpg` and `fonts/` beside it, and Typst runs with the template's fonts
only. The PDF's date, which the title page shows, is the time the zip gives its `gradle.properties`: the commit's for
`git archive` of a commit, the archive's for `git archive` of a tree, as a release workflow makes. A rebuild of the
same zip gives the same PDF.

It refuses a manual that imports a Typst package, a zip that already holds a manual, and a zip whose manual folder
holds one of the template's files or the ATAK SDK's `titlepage.svg`. It prints each zip's new sha256. It needs no ATAK
SDK and no network, and unlike the replay it runs on Windows too.

In CI, `.github/actions/tpp-manual` runs it on a release's zips before they are uploaded
([docs/ci.md](docs/ci.md#the-user-manual)).

## Read TPP's results

`tpp-result` reads the zips TPP returns, so you do not have to unpack them by hand:

```sh
uv run tpp-result ~/Downloads/<submitter>-20261106-094702.zip ...
```

For each zip it prints the plugin's root folder, the ATAK line, the SDK release TPP built against, and `PASS` or `FAIL`
with Gradle's reason and, for a known cause, what to do. For a built APK it prints the sha256 and whether TPP's
certificate is the only signer, read from the APK Signing Block (`signed_build.yml` verifies the signature itself). It
lists each Fortify finding with its file and line, and each dependency-check CVE, marking the ones known to be false.
It exits non-zero when a build failed, Fortify found anything, or a CVE is not known to be false.

## Attach TPP's signed APKs

`tpp-upload` puts the APKs TPP returned on their plugin's GitHub release:

```sh
uv run tpp-upload --dry-run ~/Downloads/myplugin-atak56 ~/Downloads/myplugin-atak58.zip
```

A path can be an APK file, whatever its name, a folder (it takes the `.apk` files in it), or a zip of APKs, which is
how TPP's Drive download comes. For each APK it reads the package, version and ATAK line with `aapt2` and finds the
release `v<version>`. It uploads the APK there as `<ROOT>-<version>-atak<line>.apk`, where ROOT is the root that the
release's `<ROOT>-<version>-atak<line>.zip` for that line names, and starts the plugin's `signed_build.yml` for the
tag. Give the repository with `--repo OWNER/NAME`; OpenDefence's own plugins are found from a built-in table of their
packages.

`--dry-run` prints where each APK would go and changes nothing. Without it, nothing is uploaded until every APK has been
identified. Two APKs for one plugin, version and ATAK line refuse the run, and so do a debug build and a repository
whose default branch has no `signed_build.yml`, since nothing would check what was uploaded. A release that is no
longer a pre-release is refused too, because an APK attached to it is public before the check; `--allow-full-release`
attaches anyway. The plan says when an upload replaces an asset of the same name. The plugin's `signed_build.yml`, not
this tool, checks the signature and publishes the release.

## Requirements

- Python 3.12 or later and [uv](https://docs.astral.sh/uv/).
- A JDK 17 (`--java-home` or `JAVA_HOME`), as TPP uses, with its `keytool`.
- The Android SDK (`--android-home` or `ANDROID_HOME`), `git` and `openssl` on `PATH`.
- Each ATAK line's CIV SDK from TAK.gov, in a folder that names its release, as the download does. The replay reads
  `atak-gradle-takdev.jar`, `main.jar`, `atak-javadoc.jar`, `atak.apk`, `proguard-release-keep.txt` and `mapping.txt`
  from it, and refuses a folder that lacks one. The download has no `mapping.txt`: add an empty one.
- Network access to Maven Central, Google Maven and the Gradle Plugin Portal.
- For `tpp-sbom-trust`: what the plugin's own build needs (its JDK, and the Android SDK and ATAK SDK it is set up with,
  in `local.properties` or the environment), and network access to the Gradle Plugin Portal.
- For `tpp-manual`: [Typst](https://github.com/typst/typst/releases) 0.13 (`--typst` or `typst` on `PATH`), the
  release the template is tested with.
- For `tpp-upload`: `aapt2` from the highest build-tools version in the Android SDK, and the GitHub CLI `gh`, logged in
  with rights on the plugin's repository.

A run's files go in `./work` (`--work`): the trees, the stand-ins (their large files are symlinks into the SDK), the
certificate and truststore, the Gradle homes and the logs. Delete it when you are done, and never commit it. `--clean`
deletes each line's files except its logs as soon as that line's replay ends, as CI does to fit every line on the
runner's disk.

## Security

- The ATAK SDK may not be redistributed, so this repository holds no SDK files. The stand-in is built from a local SDK
  on each run (in CI, from a private package), and the `no-sdk-files` hook refuses SDK files, archives, keystores and
  certificates.
- The replayed build never sees a real TAK credential. Its password is random per run, and the run fails if the build
  log shows it.
- The server listens on 127.0.0.1 only, serves the stand-in read-only, and stops when the build ends. Only the replayed
  build's own truststore trusts its certificate.
- Each tool starts other programs with a fixed argument list and no shell: `tpp-preflight` runs `git`, `openssl`, the
  JDK's `keytool` and the plugin's Gradle wrapper; `tpp-sbom-trust` runs `git` and the plugin's Gradle wrapper;
  `tpp-manual` runs Typst; and `tpp-upload` runs `aapt2` and `gh`. `tpp-check` and `tpp-result` run nothing: they read
  the checkout or the zips, and `tpp-check` fetches POMs.
- `tpp-sbom-trust` changes only the checkout's `gradle/verification-metadata.xml`, and removes its worktree when done.
- The plugin's build runs with your rights, as any local build does.

## In CI

`action.yml` makes this repository a composite GitHub Action, so a plugin repository's pull requests can be replayed
on a GitHub-hosted runner. Pin the action by its full commit sha:

```yaml
- uses: pvarki/python-tpp-preflight@<full commit sha>
```

The action takes the ATAK SDK files from a private container image you publish yourself, checks them against the
hashes in `atak-sdks.sha256`, and deletes them when the replay ends. The signed-build check and the vulnerability scan
are shared the same way, as reusable workflows. [docs/ci.md](docs/ci.md) has what a plugin needs and the setup.

## Development

See [AGENTS.md](AGENTS.md).

## Licence

MIT ([LICENSE](LICENSE)). The OpenDefence logo and the title image in `src/tpp_preflight/manual_template/` are not
covered by it, and the fonts there are under the SIL Open Font License 1.1.
