"""A stand-in for TAK's repository (artifacts.tak.gov), built from the developer's own ATAK SDK on each run.

TAK's repository serves takdev and the SDK as Maven artifacts. The stand-in publishes the local SDK's files under the
same coordinates, at one newer patch release only: TAK's repository has held newer patch releases than TAK.gov's SDK
download, and not the download's own (SDK 5.6.0.18, repository 5.6.0.26), so a build pinned to its SDK fails there as
it fails here. Large files are symlinked, never
copied, and nothing here leaves the developer's machine: the SDK may not be redistributed.
"""

import re
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

#: takdev's groups for coreRules, mapping and apk: production builds (TPP), debug builds, and the rest.
RULE_GROUPS = ("release", "sdk", "odk")
#: The files build() reads from an SDK folder. TAK.gov's download has no mapping.txt; the replay serves an empty one.
SDK_FILES = (
    "atak-gradle-takdev.jar",
    "main.jar",
    "atak-javadoc.jar",
    "atak.apk",
    "proguard-release-keep.txt",
    "mapping.txt",
)
_SDK_VERSION = re.compile(r"(?<![\d.])(\d+\.\d+\.\d+\.\d+)(?![\d.])")


def sdk_version(sdk: Path) -> str:
    """The SDK release its folder names, as in TAK.gov's download (ATAK-CIV-5.6.0.18-SDK)."""
    found = _SDK_VERSION.findall(sdk.name)
    if len(found) != 1:
        raise ValueError(f"{sdk.name}: name one SDK release in the folder name, as TAK.gov's download does")
    return str(found[0])


def newer_patch(version: str) -> str:
    """The next patch release: 5.6.0.18 gives 5.6.0.19."""
    head, last = version.rsplit(".", 1)
    return f"{head}.{int(last) + 1}"


def line_of(version: str) -> str:
    """The ATAK line (major.minor) of an SDK release."""
    return ".".join(version.split(".")[:2])


def takdev_version(jar: Path) -> str:
    """takdev's version, from its manifest."""
    with zipfile.ZipFile(jar) as archive:
        manifest = archive.read("META-INF/MANIFEST.MF").decode("utf-8")
    match = re.search(r"^takdevVersion:\s*(\S+)", manifest, re.MULTILINE)
    if match is None:
        raise ValueError(f"{jar}: no takdevVersion in its manifest")
    return match.group(1)


def _pom(group: str, name: str, version: str, packaging: str | None) -> str:
    kind = f"<packaging>{packaging}</packaging>" if packaging else ""
    return (
        '<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
        f"<groupId>{group}</groupId><artifactId>{name}</artifactId><version>{version}</version>{kind}</project>"
    )


def _metadata(group: str, name: str, versions: Sequence[str]) -> str:
    listed = "".join(f"<version>{v}</version>" for v in versions)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><metadata><groupId>{group}</groupId><artifactId>{name}</artifactId>'
        f"<versioning><latest>{versions[-1]}</latest><release>{versions[-1]}</release>"
        f"<versions>{listed}</versions></versioning></metadata>"
    )


def publish(
    out: Path,
    module: str,
    versions: Sequence[str],
    files: Mapping[str, Path],
    packaging: str | None = None,
) -> None:
    """Publish `module` (group:name) at each version: a POM, each file by extension (symlinked) and the listing."""
    group, name = module.split(":")
    base = out / group.replace(".", "/") / name
    for version in versions:
        folder = base / version
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}-{version}.pom").write_text(_pom(group, name, version, packaging), encoding="utf-8")
        for extension, source in files.items():
            link = folder / f"{name}-{version}.{extension}"
            link.unlink(missing_ok=True)
            link.symlink_to(source.resolve())
    (base / "maven-metadata.xml").write_text(_metadata(group, name, versions), encoding="utf-8")


def build(sdk: Path, out: Path, versions: Sequence[str] | None = None) -> list[str]:
    """Build the stand-in under `out` from the SDK folder; return the SDK versions it publishes."""
    missing = [name for name in SDK_FILES if not (sdk / name).is_file()]
    if missing:
        hint = (
            "; TAK.gov's download has no mapping.txt: add an empty one, which is what the replay serves"
            if "mapping.txt" in missing
            else ""
        )
        raise ValueError(f"{sdk}: the SDK folder lacks {', '.join(missing)}{hint}")
    published = list(versions) if versions else [newer_patch(sdk_version(sdk))]
    out.mkdir(parents=True, exist_ok=True)
    takdev = sdk / "atak-gradle-takdev.jar"
    publish(out, "com.atakmap.gradle:atak-gradle-takdev", [takdev_version(takdev)], {"jar": takdev})
    publish(out, "com.atakmap.app.civ.common:api", published, {"jar": sdk / "main.jar"})
    publish(out, "com.atakmap.app.civ.common:javadoc", published, {"jar": sdk / "atak-javadoc.jar"})
    empty = out / "empty.zip"
    with zipfile.ZipFile(empty, "w"):
        pass
    apk = out / "atak-apk.zip"  # takdev reads the ATAK APK out of a zip
    if not apk.exists():
        with zipfile.ZipFile(apk, "w", zipfile.ZIP_STORED) as archive:
            archive.write(sdk / "atak.apk", "atak.apk")
    for group in (f"com.atakmap.app.civ.{g}" for g in RULE_GROUPS):
        publish(out, f"{group}:apk", published, {"jar": apk, "zip": apk, "apk": sdk / "atak.apk"})
        rules = sdk / "proguard-release-keep.txt"
        publish(out, f"{group}:coreRules", published, {"txt": rules, "jar": empty}, packaging="txt")
        mapping = sdk / "mapping.txt"
        publish(out, f"{group}:mapping", published, {"txt": mapping, "zip": empty, "jar": empty}, packaging="txt")
    return published
