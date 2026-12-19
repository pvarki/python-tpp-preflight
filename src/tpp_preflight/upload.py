"""tpp-upload: attach the APKs TPP returned to their plugin's GitHub release, and start its signed_build.yml.

Each APK says which plugin, version and ATAK line it is. The release `v<version>` already holds the source zips
`<ROOT>-<version>-atak<line>.zip` that went to TPP; the APK goes next to them as `<ROOT>-<version>-atak<line>.apk`.
The plugin's signed_build.yml checks the signature and publishes; this tool only uploads and starts it, and refuses
to upload to a repository that has no such workflow.
"""

import argparse
import json
import os
import re
import shutil

# The tool runs aapt2 and the GitHub CLI, each with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from tpp_preflight.bake import tool

REPOS = {
    "fi.opendefence.atak.main": "pvarki/atak-kotlin-opendefence-mainplugin",
    "fi.opendefence.atak.matrix": "pvarki/atak-kotlin-opendefence-matrix-plugin",
    "fi.opendefence.atak.voice": "pvarki/atak-kotlin-opendefence-voiceplugin",
    "fi.opendefence.atak.uavops": "pvarki/atak-kotlin-opendefence-uavops-plugin",
    "fi.opendefence.atak.plugintemplate": "pvarki/atak-kotlin-opendefence-plugin-template",
}
WORKFLOW = "signed_build.yml"

PACKAGE_FIELD = re.compile(r"(\w+)='([^']*)'")
DEBUGGABLE = re.compile(r"application-debuggable")
PLUGIN_API = re.compile(r':name\(0x[0-9a-f]+\)="plugin-api"')
META_VALUE = re.compile(r':value\(0x[0-9a-f]+\)="([^"]*)"')
ATAK_API = re.compile(r"com\.atakmap\.app@(\d+)\.(\d+)\.\d+\.CIV")
VERSION = re.compile(r"\d+\.\d+\.\d+\+\d+")
REPOSITORY = re.compile(r"[\w.-]+/[\w.-]+")
ROOT = re.compile(r"[A-Za-z0-9._-]+")


class UploadError(Exception):
    """Something the developer can fix: a message for stderr, not a traceback."""


@dataclass(frozen=True)
class Apk:
    """An APK to identify: where the developer pointed at it, and the file to read."""

    source: str
    path: Path


@dataclass(frozen=True)
class Target:
    """An identified APK and where it goes."""

    source: str
    path: Path
    repo: str
    tag: str
    line: str
    name: str
    prerelease: bool
    replaces: bool

    def plan_line(self) -> str:
        """What the plan says of this APK; the notes say when the upload touches a published release or an asset."""
        notes = []
        if not self.prerelease:
            notes.append("not a pre-release")
        if self.replaces:
            notes.append("replaces the asset of that name")
        return f"{self.source} -> {self.repo} {self.tag} {self.name}" + (f" ({', '.join(notes)})" if notes else "")


@dataclass(frozen=True)
class Release:
    """What `gh release view` says of a release: the names of its assets and whether it is still a pre-release."""

    assets: list[str]
    prerelease: bool


@dataclass
class Asked:
    """What gh has already answered, so that each repository and release is asked about once."""

    workflows: dict[str, str] = field(default_factory=dict)  # repository -> why it cannot start the workflow, or ""
    releases: dict[tuple[str, str], Release] = field(default_factory=dict)


def run(command: list[str]) -> str:
    """Run a program with a fixed argument list and return its stdout; the tests replace this."""
    try:
        # command is built here from the APK's own metadata, the repository table and release asset names.
        done = subprocess.run(  # noqa: S603 # nosec B603
            [tool(command[0]), *command[1:]], check=True, capture_output=True, text=True
        )
    except subprocess.CalledProcessError as exc:
        raise UploadError(f"{' '.join([Path(command[0]).name, *command[1:3]])} failed: {exc.stderr.strip()}") from exc
    return done.stdout


def parse_badging(text: str) -> tuple[str, str]:
    """The package name and versionName from `aapt2 dump badging`."""
    for line in text.splitlines():
        if line.startswith("package:"):
            fields = dict(PACKAGE_FIELD.findall(line))
            if "name" in fields and "versionName" in fields:
                return fields["name"], fields["versionName"]
            break
    raise UploadError("the APK has no package name and versionName")


def is_debuggable(badging: str) -> bool:
    """Whether `aapt2 dump badging` says the APK is a debug build, which TPP never returns."""
    return any(DEBUGGABLE.match(line) for line in badging.splitlines())


def parse_line(xmltree: str) -> str:
    """The ATAK line (`5.6`) the manifest's plugin-api meta-data names."""
    waiting = False
    for text in xmltree.splitlines():
        if text.lstrip().startswith("E:"):
            waiting = False
        elif PLUGIN_API.search(text):
            waiting = True
        elif waiting and (value := META_VALUE.search(text)):
            found = ATAK_API.fullmatch(value[1])
            if found is None:
                raise UploadError(f"plugin-api is {value[1]!r}, not com.atakmap.app@<major>.<minor>.<patch>.CIV")
            return f"{found[1]}.{found[2]}"
    raise UploadError("the manifest has no plugin-api meta-data")


def version_key(name: str) -> tuple[int, ...]:
    """A build-tools folder's version as numbers, so that 36.1.0 sorts above 36.0.0 and 9.0.0 below both."""
    return tuple(int(part) for part in re.findall(r"\d+", name))


def aapt2_name() -> str:
    """aapt2's file name in build-tools: aapt2.exe on Windows."""
    return "aapt2.exe" if os.name == "nt" else "aapt2"


def find_aapt2(android_home: Path) -> Path:
    """The aapt2 in the highest-versioned build-tools folder that has one."""
    name = aapt2_name()
    tools = android_home / "build-tools"
    folders = [folder for folder in tools.glob("*") if (folder / name).is_file()]
    if not folders:
        raise UploadError(f"no {name} in {tools}/<version>/")
    return max(folders, key=lambda folder: version_key(folder.name)) / name


def unzip(archive: Path, work: Path) -> list[Apk]:
    """Extract every .apk member of a zip into its own folder under `work`, named by the member's base name only."""
    found = []
    try:
        with zipfile.ZipFile(archive) as zipped:
            for member in zipped.infolist():
                name = PureWindowsPath(member.filename).name
                if member.is_dir() or not name.lower().endswith(".apk"):
                    continue
                target = Path(tempfile.mkdtemp(dir=work)) / name
                with zipped.open(member) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
                found.append(Apk(f"{archive}:{member.filename}", target))
    except zipfile.BadZipFile as exc:
        raise UploadError(f"{archive}: not a zip file") from exc
    return found


def expand(paths: list[Path], work: Path) -> tuple[list[Apk], list[str]]:
    """The APKs in each path (an .apk, a folder or a .zip), and a message for each path that holds none."""
    apks: list[Apk] = []
    errors: list[str] = []
    for path in paths:
        found: list[Apk] = []
        try:
            if path.is_dir():
                found = [Apk(str(p), p) for p in sorted(path.rglob("*")) if p.is_file() and p.suffix.lower() == ".apk"]
            elif path.is_file() and path.suffix.lower() == ".zip":
                found = unzip(path, work)
            elif path.is_file():  # named on purpose, whatever its name: aapt2 says whether it is an APK
                found = [Apk(str(path), path)]
            else:
                raise UploadError(f"{path}: no such file or folder")
            if not found:
                raise UploadError(f"{path}: no .apk file in it")
        except UploadError as exc:
            errors.append(str(exc))
        apks += found
    return apks, errors


def check_workflow(repo: str, asked: Asked) -> None:
    """Refuse a repository whose default branch has no signed_build.yml: nothing would check an APK uploaded to it."""
    if repo not in asked.workflows:
        try:
            run(["gh", "workflow", "view", WORKFLOW, "--repo", repo])
            asked.workflows[repo] = ""
        except UploadError as exc:
            asked.workflows[repo] = f"cannot start {WORKFLOW} in {repo}: {exc}"
    if asked.workflows[repo]:
        raise UploadError(asked.workflows[repo])


def release_of(repo: str, tag: str, asked: Asked) -> Release:
    """The assets and pre-release state of a release, read once per repository and tag."""
    if (repo, tag) not in asked.releases:
        said = run(["gh", "release", "view", tag, "--repo", repo, "--json", "assets,isPrerelease"])
        try:
            data = json.loads(said)
            # Anything but a plain true counts as published, which the plan refuses unless told otherwise.
            release = Release([asset["name"] for asset in data["assets"]], data["isPrerelease"] is True)
        except (ValueError, KeyError, TypeError) as exc:
            raise UploadError(f"gh release view gave no assets and isPrerelease for {tag} in {repo}") from exc
        asked.releases[(repo, tag)] = release
    return asked.releases[(repo, tag)]


def root_of(assets: list[str], repo: str, tag: str, version: str, line: str) -> str:
    """ROOT of the release's `<ROOT>-<version>-atak<line>.zip`, the name the APK's upload takes."""
    suffix = f"-{version}-atak{line}.zip"
    roots = {name.removesuffix(suffix) for name in assets if name.endswith(suffix) and len(name) > len(suffix)}
    if not roots:
        raise UploadError(f"release {tag} in {repo} has no ATAK {line} zip")
    if len(roots) > 1:
        raise UploadError(f"release {tag} in {repo} has several ATAK {line} zips: {', '.join(sorted(roots))}")
    (root,) = roots
    if not ROOT.fullmatch(root):
        raise UploadError(f"release {tag} in {repo}: {root!r} is not usable in a file name")
    return root


def identify(aapt2: Path, apk: Apk, repo: str | None, asked: Asked, allow_full: bool) -> Target:
    """Read the APK's package, version and ATAK line and work out its repository, tag and upload name."""
    badging = run([str(aapt2), "dump", "badging", str(apk.path)])
    package, version = parse_badging(badging)
    if is_debuggable(badging):
        raise UploadError("it is a debug build, not one TPP signed")
    line = parse_line(run([str(aapt2), "dump", "xmltree", "--file", "AndroidManifest.xml", str(apk.path)]))
    if not VERSION.fullmatch(version):
        raise UploadError(f"versionName {version!r} is not major.minor.patch+yymmdd")
    repo = repo or REPOS.get(package)
    if repo is None:
        raise UploadError(f"no repository is known for package {package}; give one with --repo")
    tag = f"v{version}"
    check_workflow(repo, asked)
    release = release_of(repo, tag, asked)
    root = root_of(release.assets, repo, tag, version, line)
    if not release.prerelease and not allow_full:
        raise UploadError(
            f"release {tag} in {repo} is not a pre-release, so an APK attached to it is public before {WORKFLOW} "
            "checks it; --allow-full-release attaches it anyway"
        )
    name = f"{root}-{version}-atak{line}.apk"
    return Target(apk.source, apk.path, repo, tag, line, name, release.prerelease, name in release.assets)


def plan(aapt2: Path, apks: list[Apk], repo: str | None, allow_full: bool) -> tuple[list[Target], list[str]]:
    """Identify every APK; return the targets and a message for each APK that failed or repeats another's line."""
    asked = Asked()
    seen: dict[tuple[str, str, str], str] = {}
    targets: list[Target] = []
    errors: list[str] = []
    for apk in apks:
        try:
            target = identify(aapt2, apk, repo, asked, allow_full)
        except UploadError as exc:
            errors.append(f"{apk.source}: {exc}")
            continue
        key = (target.repo, target.tag, target.line)
        if key in seen:
            errors.append(f"{apk.source} and {seen[key]} are both ATAK {target.line} for {target.repo} {target.tag}")
            continue
        seen[key] = apk.source
        targets.append(target)
    return targets, errors


def publish(targets: list[Target]) -> None:
    """Upload each APK under its name, then start signed_build.yml once per repository and tag."""
    fresh = Asked()  # signed_build.yml may have published a release since the plan read it: read all again, first
    for target in targets:
        if target.prerelease and not release_of(target.repo, target.tag, fresh).prerelease:
            raise UploadError(
                f"release {target.tag} in {target.repo} was published after the plan read it; nothing uploaded"
            )
    for target in targets:
        with tempfile.TemporaryDirectory() as folder:
            named = Path(folder) / target.name
            shutil.copyfile(target.path, named)
            run(["gh", "release", "upload", target.tag, str(named), "--repo", target.repo, "--clobber"])
    for repo, tag in dict.fromkeys((target.repo, target.tag) for target in targets):
        run(["gh", "workflow", "run", WORKFLOW, "--repo", repo, "-f", f"tag={tag}"])
        print(f"Started {WORKFLOW} for {tag}: https://github.com/{repo}/actions/workflows/{WORKFLOW}")


def repository(value: str) -> str:
    if not REPOSITORY.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not OWNER/NAME")
    return value


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-upload", description=__doc__)
    parser.add_argument(
        "paths",
        metavar="PATH",
        type=Path,
        nargs="+",
        help="an APK file (any name), a folder holding .apk files, or a .zip holding them",
    )
    parser.add_argument(
        "--android-home",
        type=Path,
        default=os.environ.get("ANDROID_HOME", str(Path.home() / "Library/Android/sdk")),
        help="the Android SDK, for aapt2 (default $ANDROID_HOME)",
    )
    parser.add_argument("--repo", type=repository, help="the GitHub repository (OWNER/NAME) of every APK given")
    parser.add_argument(
        "--allow-full-release",
        action="store_true",
        help="also attach to a release that is no longer a pre-release, where the APK is public before it is checked",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the plan; upload nothing, start nothing")
    return parser.parse_args(argv)


def execute(args: argparse.Namespace) -> int:
    aapt2 = find_aapt2(args.android_home)
    with tempfile.TemporaryDirectory() as scratch:
        apks, errors = expand(args.paths, Path(scratch))
        targets, failed = plan(aapt2, apks, args.repo, args.allow_full_release)
        errors += failed
        if errors:
            for error in errors:
                print(f"tpp-upload: {error}", file=sys.stderr)
            return 1
        if args.dry_run:
            print("Dry run: nothing uploaded.")
        for target in targets:
            print(target.plan_line())
        if not args.dry_run:
            publish(targets)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    try:
        return execute(args)
    except (UploadError, OSError) as exc:
        print(f"tpp-upload: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
