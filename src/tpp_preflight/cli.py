"""tpp-preflight: replay TPP's build of a plugin for each ATAK line, and say whether TPP should build it."""

import argparse
import hashlib
import os
import re
import secrets
import shutil

# The tool replays a build: it runs the plugin's Gradle wrapper with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import zipfile
from importlib import resources
from pathlib import Path

from tpp_preflight import fakerepo, mirror
from tpp_preflight.bake import bake, unpack
from tpp_preflight.serve import certificates, serve
from tpp_preflight.tpp import Verdict, pitfalls, read_log, with_tpp_settings


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-preflight", description=__doc__)
    parser.add_argument("checkout", type=Path, nargs="?", help="the plugin's git checkout")
    parser.add_argument(
        "--zip",
        type=Path,
        action="append",
        default=[],
        help="replay this TPP source zip as it is, instead of a commit of the checkout; once per line",
    )
    parser.add_argument(
        "--sdk",
        type=Path,
        action="append",
        required=True,
        help="an ATAK SDK folder as TAK.gov ships it (ATAK-CIV-5.6.0.18-SDK); once per line",
    )
    parser.add_argument("--ref", default="HEAD", help="the commit to replay (default HEAD)")
    parser.add_argument("--work", type=Path, default=Path("work"), help="working folder (default ./work)")
    parser.add_argument(
        "--java-home", type=Path, default=os.environ.get("JAVA_HOME"), help="a JDK 17, as TPP uses (default $JAVA_HOME)"
    )
    parser.add_argument(
        "--android-home",
        type=Path,
        default=os.environ.get("ANDROID_HOME", str(Path.home() / "Library/Android/sdk")),
        help="the Android SDK (default $ANDROID_HOME)",
    )
    parser.add_argument("--task", default="assembleCivRelease", help="the Gradle task TPP runs")
    parser.add_argument(
        "--clean",
        action="store_true",
        help="when a line's replay ends, delete its files but the logs, so the next line has the disk (CI)",
    )
    args = parser.parse_args(argv)
    if args.java_home is None:
        parser.error("set --java-home or JAVA_HOME to a JDK 17")
    if (args.checkout is None) == (not args.zip):
        parser.error("give either the plugin's checkout or --zip")
    return args


def zip_line(zip_path: Path) -> str:
    """The ATAK line (major.minor) a source zip is built for, from its gradle.properties."""
    with zipfile.ZipFile(zip_path) as archive:
        name = next((n for n in archive.namelist() if n.count("/") == 1 and n.endswith("/gradle.properties")), None)
        if name is None:
            raise ValueError(f"{zip_path}: no gradle.properties under its root folder")
        properties = archive.read(name).decode("utf-8")
    match = re.search(r"^atakVersion=(\d+\.\d+)\.", properties, re.MULTILINE)
    if match is None:
        raise ValueError(f"{zip_path}: gradle.properties has no atakVersion")
    return match.group(1)


def pairs(args: argparse.Namespace) -> list[tuple[Path, Path | None]]:
    """Each replay's SDK, with the zip it replays, or None for a commit of the checkout."""
    if not args.zip:
        return [(sdk, None) for sdk in args.sdk]
    sdks = {fakerepo.line_of(fakerepo.sdk_version(sdk)): sdk for sdk in args.sdk}
    found = []
    for zip_path in args.zip:
        line = zip_line(zip_path)
        if line not in sdks:
            raise ValueError(f"{zip_path} is for ATAK {line}, and no --sdk is for that line")
        found.append((sdks[line], zip_path))
    return found


def replay(args: argparse.Namespace, sdk: Path, zip_path: Path | None = None) -> Verdict:
    version = fakerepo.sdk_version(sdk)
    line = fakerepo.line_of(version)
    work = args.work.resolve() / line
    if zip_path is None:
        tree = bake(args.checkout.resolve(), args.ref, line, work / "plugin")
    else:
        print(f"ATAK {line}: {zip_path}, sha256 {hashlib.sha256(zip_path.read_bytes()).hexdigest()}")
        tree = unpack(zip_path, work / "plugin")
    repo = work / "tak-repo"
    published = fakerepo.build(sdk, repo)
    rewritten, missing = mirror.build(tree / "gradle/verification-metadata.xml", work / "mirror")
    print(
        f"ATAK {line}: stand-in TAK repo publishes SDK {', '.join(published)}; "
        f"{len(rewritten)} POMs as the mirror rewrites them"
        + (f"; {len(missing)} POMs found nowhere" if missing else "")
    )
    certs = certificates(args.work.resolve() / "certs", args.java_home)
    server, url = serve(repo, certs, work / "tak-repo.log")
    password = secrets.token_urlsafe(24)
    properties = tree / "gradle.properties"
    known = pitfalls(properties.read_text(encoding="utf-8"))
    properties.write_text(
        with_tpp_settings(properties.read_text(encoding="utf-8"), url, password, certs.truststore), encoding="utf-8"
    )
    gradle_home = work / "gradle-home"
    shutil.rmtree(gradle_home, ignore_errors=True)
    init = resources.files("tpp_preflight") / "tpp.init.gradle.kts"
    env = {
        **os.environ,
        "JAVA_HOME": str(args.java_home),
        "ANDROID_HOME": str(args.android_home),
        "TPP_PREFLIGHT_TAK_URL": url,
        "TPP_PREFLIGHT_MIRROR": str(work / "mirror"),
        "TPP_PREFLIGHT_PASSWORD": password,
    }
    env.pop("CI", None)
    log = work / "build.log"
    try:
        with resources.as_file(init) as script, log.open("w", encoding="utf-8") as out:
            subprocess.run(  # noqa: S603 # nosec B603
                [
                    str(tree / "gradlew"),
                    "--no-daemon",
                    "--gradle-user-home",
                    str(gradle_home),
                    "--init-script",
                    str(script),
                    args.task,
                ],
                cwd=tree,
                env=env,
                stdout=out,
                stderr=subprocess.STDOUT,
                check=False,
            )
    finally:
        server.shutdown()
    apks = list((tree / "app/build/outputs/apk").rglob("*.apk"))
    verdict = read_log(log.read_text(encoding="utf-8"), password, bool(apks))
    verdict.pitfalls = known
    report(line, verdict, log)
    if args.clean:
        clean(work)
    return verdict


def clean(work: Path) -> None:
    """Delete one line's replay files but its logs, and say how much disk is left for the next line."""
    for entry in work.iterdir():
        if entry.suffix == ".log" and entry.is_file():
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    print(f"  {shutil.disk_usage(work).free / 2**30:.1f} GiB free after deleting its files")


def report(line: str, verdict: Verdict, log: Path) -> None:
    print(f"ATAK {line}: {'PASS' if verdict.passed else 'FAIL'} (log: {log})")
    for sdk_line in verdict.sdk:
        print(f"  {sdk_line}")
    for pitfall in verdict.pitfalls:
        print(f"  {pitfall}")
    if verdict.leaked:
        print("  the TAK password appears in the build log")
    if verdict.mutate_error:
        print("  TPP's init script cannot re-add its repository: the build edits repositories it did not declare")
    for failure in verdict.verification:
        print(f"  verification: {failure}")
    if verdict.kit_limit and verdict.apk_built:
        print("  ended at takdev's last step, which needs TAK's real ATAK APK: the furthest a replay gets")
    elif not verdict.succeeded and verdict.error:
        print(f"  {verdict.error}")


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    verdicts = [replay(args, sdk, zip_path) for sdk, zip_path in pairs(args)]
    return 0 if all(v.passed for v in verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
