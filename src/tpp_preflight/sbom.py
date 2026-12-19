"""tpp-sbom-trust: add to a plugin's gradle/verification-metadata.xml what TPP's SBOM step verifies.

After a successful build TPP runs a second Gradle step: a launcher build that applies the CycloneDX Gradle plugin from
the Gradle Plugin Portal, includes the plugin, and looks up the POM of every dependency of the plugin and of its build
from TAK's repository. A plugin that verifies dependencies strictly fails that step (no SBOM, no dependency-check
report; the APK is still signed) unless its metadata lists all of them: the launcher's classpath, and the dependencies'
POMs, which the plugin's own build never reads, as it reads Gradle's .module files.

Gradle records them with --write-verification-metadata: the classpath in a launcher stand-in, and the look-ups for
each ATAK line on a throwaway worktree of the checkout's HEAD (sbom.init.gradle). Only the artifacts the checkout's
metadata does not list are added to it, each with its sha256. Each POM the metadata lists that TAK's mirror rewrites
(poms.py) gets the trust line tpp-check asks for. Then both run on the checkout's metadata, with verification.

Each of the two phases runs on its own empty Gradle user home, as TPP's container starts with one: with a warm cache
Gradle reads its parsed metadata again and never touches, nor records, the parent POMs and BOMs a cold one fetches.
"""

import argparse
import os
import re
import shutil

# The tool runs git and the plugin's Gradle wrapper, each with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import tempfile
from dataclasses import dataclass
from functools import partial
from importlib import resources
from pathlib import Path

from tpp_preflight.bake import tool
from tpp_preflight.check import METADATA, trust_line, trusts, untrusted_poms
from tpp_preflight.mirror import UNKNOWN, Fetch, fetch_upstream
from tpp_preflight.poms import Coordinates

#: The CycloneDX Gradle plugin release TPP's SBOM step applies (its build.log names it); sbom.init.gradle pins it too.
CYCLONEDX = "3.4.1"
ORIGIN = f"TPP's SBOM step (org.cyclonedx.bom {CYCLONEDX})"
TASKS = ("cyclonedxBom", "sbomBuildscriptPoms")
#: TPP's launcher is an outer build that applies the CycloneDX plugin with the plugins DSL, from the Gradle Plugin
#: Portal, and includes the plugin. Its classpath (158 artifacts) is a little more than the init script's: the plugin
#: marker, and BOM and parent POMs the DSL's resolution reads.
LAUNCHER_SETTINGS = (
    'pluginManagement { repositories { gradlePluginPortal() } }\nrootProject.name = "tpp-sbom-launcher"\n'
)
LAUNCHER_BUILD = f'plugins {{ id("org.cyclonedx.bom") version "{CYCLONEDX}" }}\n'
#: Where a plugin names its ATAK lines: the template's line file, then the release workflow's LINES.
LINES_FILE = Path("gradle/atak-lines.txt")
WORKFLOW = Path(".github/workflows/push_to_main.yml")
_LINE = re.compile(r"(\d+)\.(\d+)(?:\.\d+){0,2}")
_WORKFLOW_LINES = re.compile(r"^\s*LINES:\s*([0-9. ]+)", re.MULTILINE)
_COMPONENT = re.compile(r'<component group="([^"]+)" name="([^"]+)" version="([^"]+)">(.*?)</component>', re.DOTALL)
_ARTIFACT = re.compile(r'<artifact name="([^"]+)">\s*<sha256 value="([0-9a-f]{64})"')
_ARTIFACT_NAME = re.compile(r'<artifact name="([^"]+)"')


@dataclass(frozen=True)
class Artifact:
    """One file of a module version, with the sha256 Gradle recorded for it."""

    coordinates: Coordinates
    name: str
    sha256: str


def line_of(text: str) -> str:
    """The ATAK line (major.minor) of `5.6`, `5.6.0` or `5.6.0.26`."""
    match = _LINE.fullmatch(text)
    if match is None:
        raise ValueError(f"'{text}' is not an ATAK line such as 5.6 or 5.6.0")
    return f"{match.group(1)}.{match.group(2)}"


def atak_lines(checkout: Path, given: list[str]) -> list[str]:
    """The lines to record: those given; else the first word of each line of gradle/atak-lines.txt (# starts a
    comment); else LINES in .github/workflows/push_to_main.yml. Each once, in order."""
    words = given
    if not words and (checkout / LINES_FILE).is_file():
        text = (checkout / LINES_FILE).read_text(encoding="utf-8")
        rows = (row.split("#", 1)[0].split() for row in text.splitlines())
        words = [row[0] for row in rows if row]
    if not words and (checkout / WORKFLOW).is_file():
        match = _WORKFLOW_LINES.search((checkout / WORKFLOW).read_text(encoding="utf-8"))
        words = match.group(1).split() if match else []
    if not words:
        raise ValueError(f"name the ATAK lines: as arguments, in {LINES_FILE}, or as LINES in {WORKFLOW}")
    return list(dict.fromkeys(line_of(word) for word in words))


def listed(metadata: str) -> set[tuple[Coordinates, str]]:
    """Each (module version, file) the metadata lists, whatever it holds for it."""
    return {
        (Coordinates(group, name, version), artifact)
        for group, name, version, body in _COMPONENT.findall(metadata)
        for artifact in _ARTIFACT_NAME.findall(body)
    }


def recorded(metadata: str) -> list[Artifact]:
    """Each artifact with a sha256 in metadata that Gradle wrote."""
    return [
        Artifact(Coordinates(group, name, version), artifact, sha256)
        for group, name, version, body in _COMPONENT.findall(metadata)
        for artifact, sha256 in _ARTIFACT.findall(body)
    ]


def _entry(artifact: Artifact) -> str:
    return (
        f'         <artifact name="{artifact.name}">\n'
        f'            <sha256 value="{artifact.sha256}" origin="{ORIGIN}"/>\n'
        "         </artifact>\n"
    )


def _before_line_of(text: str, index: int, insert: str) -> str:
    """`text` with `insert` put at the start of the line that holds `index`."""
    start = text.rindex("\n", 0, index) + 1
    return text[:start] + insert + text[start:]


def merge(metadata: str, source: str) -> tuple[str, list[Artifact]]:
    """The metadata with each artifact of `source` it does not list added, and the artifacts added. Nothing it lists
    changes, and nothing is trusted by pattern."""
    have = listed(metadata)
    added = [a for a in recorded(source) if (a.coordinates, a.name) not in have]
    for artifact in added:
        c = artifact.coordinates
        opening = f'<component group="{c.group}" name="{c.name}" version="{c.version}">'
        start = metadata.find(opening)
        if start >= 0:
            metadata = _before_line_of(metadata, metadata.index("</component>", start), _entry(artifact))
        else:
            block = f"      {opening}\n{_entry(artifact)}      </component>\n"
            metadata = _before_line_of(metadata, metadata.rindex("</components>"), block)
    return metadata, added


def add_trust(metadata: str, poms: list[Coordinates]) -> tuple[str, int]:
    """The metadata with a trust line for each of these POMs that no <trust> entry covers yet, and how many."""
    entries = trusts(metadata)
    lines = [
        f"         {trust_line(c)}\n"
        for c in poms
        if not any(entry.covers(c, f"{c.name}-{c.version}.pom") for entry in entries)
    ]
    if not lines:
        return metadata, 0
    if "</trusted-artifacts>" in metadata:
        at, text = "</trusted-artifacts>", "".join(lines)
    else:
        at, text = "</configuration>", "      <trusted-artifacts>\n" + "".join(lines) + "      </trusted-artifacts>\n"
    return _before_line_of(metadata, metadata.index(at), text), len(lines)


def git_bash() -> str:
    """Git for Windows' bash, found from git itself: a `bash` on PATH can be System32's WSL launcher instead."""
    git = Path(tool("git"))
    for root in git.parents[:3]:
        for candidate in (root / "bin/bash.exe", root / "usr/bin/bash.exe"):
            if candidate.is_file():
                return str(candidate)
    raise FileNotFoundError(f"no gradlew.bat in the plugin, and no Git for Windows bash beside {git} to run gradlew")


def gradlew(tree: Path) -> list[str]:
    """The command that runs the plugin's Gradle wrapper on this OS. On Windows a plugin may track only the POSIX
    gradlew, which Git for Windows' bash runs."""
    if sys.platform != "win32":
        return [str(tree / "gradlew")]
    if (tree / "gradlew.bat").is_file():
        return [str(tree / "gradlew.bat")]
    return [git_bash(), "gradlew"]


def user_home() -> Path:
    """The developer's own Gradle user home."""
    return Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")


def fresh_home(work: Path, name: str) -> Path:
    """An empty Gradle user home under `work`, with only the developer's own gradle.properties (a JDK path, a proxy)."""
    home = work / name
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    if (user_home() / "gradle.properties").is_file():
        shutil.copy2(user_home() / "gradle.properties", home / "gradle.properties")
    return home


def gradle(tree: Path, arguments: list[str], log: Path, home: Path) -> bool:
    """Run the plugin's Gradle wrapper in `tree` on the Gradle user home `home`, its output to `log`; True when Gradle
    succeeded."""
    log.parent.mkdir(parents=True, exist_ok=True)
    command = [*gradlew(tree), "--no-daemon", "--gradle-user-home", str(home), *arguments]
    with log.open("w", encoding="utf-8") as out:
        # The wrapper is the plugin's own, as in any local build of it.
        done = subprocess.run(  # noqa: S603 # nosec B603
            command, cwd=tree, stdout=out, stderr=subprocess.STDOUT, check=False
        )
    return done.returncode == 0


def step(line: str, init: Path, write: bool) -> list[str]:
    """Gradle's arguments for the step's look-ups for one ATAK line."""
    found = ["--write-verification-metadata", "sha256"] if write else []
    return [f"-PatakVersion={line}.0", "--init-script", str(init), *found, *TASKS]


def launcher(work: Path, metadata: str | None) -> Path:
    """A fresh build that applies the CycloneDX plugin from the Gradle Plugin Portal, as TPP's launcher build does,
    with `metadata` as its verification metadata (None: none yet, for Gradle to write)."""
    folder = work / "launcher"
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "gradle").mkdir(parents=True)
    (folder / "settings.gradle.kts").write_text(LAUNCHER_SETTINGS, encoding="utf-8", newline="\n")
    (folder / "build.gradle.kts").write_text(LAUNCHER_BUILD, encoding="utf-8", newline="\n")
    if metadata is not None:
        (folder / METADATA).write_text(metadata, encoding="utf-8", newline="\n")
    return folder


def failure(log: Path) -> str:
    """Gradle's own reason from a failed run's log."""
    text = log.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"\* What went wrong:\n(.*?)(?:\n\n|\n\* )", text, re.DOTALL)
    return match.group(1).strip().splitlines()[0] if match else "see the log"


def record(checkout: Path, line: str, init: Path, work: Path, home: Path) -> str | None:
    """The metadata Gradle writes for the step on a throwaway worktree of HEAD, or None when the run failed."""
    git = tool("git")
    tree = Path(tempfile.mkdtemp(prefix=f"sbom-{line}-", dir=work)) / "plugin"
    # HEAD of the developer's own checkout, into a fresh folder of this run.
    add = [git, "-C", str(checkout), "worktree", "add", "-q", "--detach", str(tree), "HEAD"]
    subprocess.run(add, check=True)  # noqa: S603 # nosec B603
    try:
        if (checkout / "local.properties").is_file():
            shutil.copy2(checkout / "local.properties", tree / "local.properties")
        shutil.copy2(checkout / METADATA, tree / METADATA)
        log = work / f"{line}-record.log"
        if not gradle(tree, step(line, init, write=True), log, home):
            print(f"ATAK {line}: recording failed: {failure(log)} (log: {log})")
            return None
        return (tree / METADATA).read_text(encoding="utf-8")
    finally:
        remove = [git, "-C", str(checkout), "worktree", "remove", "--force", str(tree)]
        subprocess.run(remove, check=False)  # noqa: S603 # nosec B603
        shutil.rmtree(tree.parent, ignore_errors=True)


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-sbom-trust", description=__doc__)
    parser.add_argument("checkout", type=Path, help="the plugin's git checkout, on its release branch")
    parser.add_argument(
        "lines",
        nargs="*",
        help=f"ATAK lines, such as 5.6 5.7 5.8 (default: {LINES_FILE}, else LINES in {WORKFLOW})",
    )
    parser.add_argument("--work", type=Path, default=Path("work"), help="working folder (default ./work)")
    return parser.parse_args(argv)


def trust_rewritten(metadata_path: Path, fetch: Fetch) -> None:
    """Add the trust line tpp-check asks for to each POM the metadata lists that TAK's mirror rewrites. A POM on the
    launcher's classpath comes from the Gradle Plugin Portal, unchanged, but the look-ups may fetch the same file
    through the mirror, and Gradle keeps one entry per file; so, like tpp-check, this does not ask where it came from."""
    metadata = metadata_path.read_text(encoding="utf-8")
    untrusted, missing = untrusted_poms(metadata, fetch)
    metadata, count = add_trust(metadata, untrusted)
    metadata_path.write_text(metadata, encoding="utf-8", newline="\n")
    print(f"tpp-sbom-trust: {count} POMs that TAK's mirror rewrites trusted")
    for coordinates in missing:
        print(f"unknown: {coordinates}.pom {UNKNOWN}")


def record_launcher(checkout: Path, work: Path, home: Path) -> str | None:
    """The metadata Gradle writes for the launcher's classpath, or None when the run failed."""
    folder = launcher(work, None)
    log = work / "launcher-record.log"
    if not gradle(checkout, ["-p", str(folder), "--write-verification-metadata", "sha256", "help"], log, home):
        print(f"launcher: recording failed: {failure(log)} (log: {log})")
        return None
    return (folder / METADATA).read_text(encoding="utf-8")


def verify(checkout: Path, lines: list[str], init: Path, work: Path, home: Path) -> bool:
    """Run the launcher and the step's look-ups for each line with verification, and say how each went."""
    passed = True
    folder = launcher(work, (checkout / METADATA).read_text(encoding="utf-8"))
    runs = [("launcher", ["-p", str(folder), "help"], "TPP's launcher classpath verifies")]
    runs += [(f"ATAK {line}", step(line, init, write=False), "TPP's SBOM step verifies") for line in lines]
    for name, arguments, success in runs:
        log = work / f"{name.removeprefix('ATAK ')}-verify.log"
        if gradle(checkout, arguments, log, home):
            print(f"{name}: {success}")
        else:
            print(f"{name}: FAIL: {failure(log)} (log: {log})")
            passed = False
    return passed


def add_recorded(checkout: Path, lines: list[str], init: Path, work: Path, home: Path) -> bool:
    """Record the look-ups for each line, then the launcher's classpath, and add what the checkout's metadata does not
    list; False when a recording failed."""
    metadata_path = checkout / METADATA
    recordings = [(f"ATAK {line}", partial(record, checkout, line, init, work, home)) for line in lines]
    recordings += [("launcher", partial(record_launcher, checkout, work, home))]
    for name, recording in recordings:
        written = recording()
        if written is None:
            return False
        metadata, new = merge(metadata_path.read_text(encoding="utf-8"), written)
        metadata_path.write_text(metadata, encoding="utf-8", newline="\n")
        print(f"{name}: {len(new)} artifacts added")
    return True


def main(argv: list[str] | None = None, fetch: Fetch = fetch_upstream) -> int:
    args = arguments(argv)
    checkout = args.checkout.resolve()
    metadata_path = checkout / METADATA
    if not metadata_path.is_file():
        print(f"tpp-sbom-trust: {metadata_path} is missing", file=sys.stderr)
        return 1
    try:
        lines = atak_lines(checkout, args.lines)
    except ValueError as error:
        print(f"tpp-sbom-trust: {error}", file=sys.stderr)
        return 1
    work = args.work.resolve() / "sbom"
    work.mkdir(parents=True, exist_ok=True)
    homes = [fresh_home(work, "gradle-home-record"), fresh_home(work, "gradle-home-verify")]
    try:
        with resources.as_file(resources.files("tpp_preflight") / "sbom.init.gradle") as init:
            if not add_recorded(checkout, lines, init, work, homes[0]):
                return 1
            trust_rewritten(metadata_path, fetch)
            passed = verify(checkout, lines, init, work, homes[1])
    finally:
        # Each holds a whole Gradle cache; the logs under `work` stay.
        for home in homes:
            shutil.rmtree(home, ignore_errors=True)
    print(
        f"tpp-sbom-trust: commit {METADATA.as_posix()} in the release PR"
        if passed
        else "tpp-sbom-trust: the step still fails"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
