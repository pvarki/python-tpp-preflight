"""tpp-manual: build a plugin's user manual with OpenDefence's template and add it to the plugin's TPP source zips.

The plugin's repository holds only its manual's content, `docs/user_manual/usermanual.typ` and its images. The layout,
title page and fonts are the template in `manual_template/`, so the PDF is built here, just before the zips go to TPP.
Each zip gets its own PDF, with the plugin version and ATAK line read from the zip's own gradle.properties, at
`<root>/app/src/main/assets/usermanual.pdf`.
"""

import argparse
import hashlib
import re
import shutil

# The tool runs Typst with a fixed argument list and no shell.
import subprocess  # nosec B404
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from tpp_preflight.bake import tool

#: Where the manual's content sits in the plugin, and where the PDF goes, both under the zip's root folder.
CONTENT = "docs/user_manual/"
ENTRY = "app/src/main/assets/usermanual.pdf"
#: The template, beside this module, and the files of it the PDF is built with (manual_template/README.md).
TEMPLATE = Path(__file__).with_name("manual_template")
TEMPLATE_FILES = ("formatting.typ", "od-logo.svg", "od-title-bg.jpg", "fonts")
#: Names a plugin's manual folder may not hold: the template's own, and the ATAK SDK's, which may not be redistributed.
RESERVED = (*TEMPLATE_FILES, "titlepage.svg")
#: The Typst release the template is tested with, as CI installs it.
TYPST_VERSION = "0.13."
_IMPORT = re.compile(r"@([a-z0-9-]+)/([a-z0-9-]+):(\d+\.\d+\.\d+)")
_VERSION_FIELDS = ("plugin-version", "platform-version")


class ManualError(Exception):
    """A manual that cannot be built or added; the zip is left as it was."""


def root_of(names: list[str]) -> str:
    """The zip's one root folder, which TPP requires and names the APK after."""
    roots = {name.split("/", 1)[0] for name in names}
    if len(roots) != 1 or not all("/" in name for name in names):
        raise ManualError("the zip must hold one root folder, as TPP requires")
    return roots.pop()


def properties_of(text: str) -> tuple[str, str]:
    """pluginVersion and atakVersion from gradle.properties."""
    found = {}
    for key in ("pluginVersion", "atakVersion"):
        match = re.search(rf"^{key}=(\S+)\s*$", text, re.MULTILINE)
        if match is None:
            raise ManualError(f"gradle.properties has no {key}")
        found[key] = match.group(1)
    return found["pluginVersion"], found["atakVersion"]


def with_versions(source: str, plugin: str, atak: str) -> str:
    """usermanual.typ with the plugin version and the ATAK line on its title page."""
    for field, value in zip(_VERSION_FIELDS, (plugin, atak), strict=True):
        pattern = re.compile(rf'{field}: "[^"\n]*"')
        if len(pattern.findall(source)) != 1:
            raise ManualError(f'usermanual.typ must set {field}: "…" once, for the build to fill in')
        source = pattern.sub(f'{field}: "{value}"', source)
    return source


def typst_version(typst: str) -> str:
    """Typst's version, refused unless it is the release the template is tested with."""
    # typst is a program the developer installed, run with a fixed argument list.
    out = subprocess.run([typst, "--version"], capture_output=True, text=True, check=True).stdout  # noqa: S603 # nosec B603
    match = re.match(r"typst (\S+)", out)
    if match is None or not match.group(1).startswith(TYPST_VERSION):
        raise ManualError(f"the template needs Typst {TYPST_VERSION}x, and {typst} is {out.strip() or 'unknown'}")
    return match.group(1)


def imports(folder: Path) -> set[tuple[str, str, str]]:
    """Every Typst package the .typ files in the folder import."""
    found = set()
    for path in folder.rglob("*.typ"):
        found.update(_IMPORT.findall(path.read_text(encoding="utf-8")))
    return found


def timestamp(info: zipfile.ZipInfo) -> int:
    """A zip entry's time, which `git archive` sets to the commit's, as a Unix time."""
    return int(datetime(*info.date_time, tzinfo=UTC).timestamp())


def build(zip_path: Path, typst: str) -> tuple[bytes, str, str]:
    """The manual's PDF for one zip, with the plugin version and ATAK line it names."""
    with zipfile.ZipFile(zip_path) as archive, tempfile.TemporaryDirectory(prefix="tpp-manual-") as scratch:
        names = archive.namelist()
        root = root_of(names)
        if f"{root}/{ENTRY}" in names:
            raise ManualError(f"it already holds {root}/{ENTRY}")
        properties = archive.getinfo(f"{root}/gradle.properties")
        plugin, atak = properties_of(archive.read(properties).decode("utf-8"))
        content = [name for name in names if name.startswith(f"{root}/{CONTENT}") and not name.endswith("/")]
        if f"{root}/{CONTENT}usermanual.typ" not in content:
            raise ManualError(f"it has no {root}/{CONTENT}usermanual.typ")
        work = Path(scratch) / "manual"
        for name in content:
            relative = name[len(f"{root}/{CONTENT}") :]
            if relative.split("/", 1)[0] in RESERVED:
                raise ManualError(f"{name} would replace the template's own {relative.split('/', 1)[0]}")
            target = (work / relative).resolve()
            if not target.is_relative_to(work.resolve()):
                raise ManualError(f"{name} points outside the manual's folder")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
        for name in TEMPLATE_FILES:
            source = TEMPLATE / name
            if source.is_dir():
                shutil.copytree(source, work / name)
            else:
                shutil.copyfile(source, work / name)
        typ = work / "usermanual.typ"
        typ.write_text(with_versions(typ.read_text(encoding="utf-8"), plugin, atak), encoding="utf-8")
        wanted = sorted(f"@{n}/{p}:{v}" for n, p, v in imports(work))
        if wanted:
            raise ManualError(f"the manual imports {', '.join(wanted)}: the template needs no Typst package")
        package_path = Path(scratch) / "packages"
        package_path.mkdir()
        package_cache = Path(scratch) / "package-cache"
        pdf = Path(scratch) / "usermanual.pdf"
        # Typst runs on the manual's own folder: the template's fonts only, and no package.
        result = subprocess.run(  # noqa: S603 # nosec B603
            [
                typst,
                "compile",
                "--root",
                str(work),
                "--font-path",
                str(work),
                "--ignore-system-fonts",
                "--package-path",
                str(package_path),
                "--package-cache-path",
                str(package_cache),
                "--creation-timestamp",
                str(timestamp(properties)),
                str(typ),
                str(pdf),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0 or not pdf.exists():
            raise ManualError(f"Typst failed:\n{result.stderr.strip()}")
        # Typst falls back to its own fonts without failing; a manual in the wrong font must not ship.
        unknown = sorted(set(re.findall(r"warning: unknown font family: (.+)", result.stderr)))
        if unknown:
            raise ManualError(f"the template's fonts are missing ({', '.join(unknown)}): reinstall tpp-preflight")
        if package_cache.exists() and any(package_cache.iterdir()):
            raise ManualError("Typst fetched a package, and the manual may import none")
        return pdf.read_bytes(), plugin, atak


def add(zip_path: Path, pdf: bytes) -> str:
    """Add the PDF to the zip, through a copy that replaces it only when whole; return the zip's sha256."""
    with zipfile.ZipFile(zip_path) as archive:
        root = root_of(archive.namelist())
        when = archive.getinfo(f"{root}/gradle.properties").date_time
    copy = zip_path.with_name(f".{zip_path.name}.tpp-manual")
    shutil.copyfile(zip_path, copy)
    try:
        with zipfile.ZipFile(copy, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            info = zipfile.ZipInfo(f"{root}/{ENTRY}", date_time=when)
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, pdf)
        copy.replace(zip_path)
    finally:
        copy.unlink(missing_ok=True)
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-manual", description=__doc__)
    parser.add_argument("zip", type=Path, nargs="+", help="a TPP source zip, one per ATAK line")
    parser.add_argument("--typst", default="typst", help=f"the Typst {TYPST_VERSION}x program (default typst on PATH)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    try:
        typst = args.typst if Path(args.typst).is_file() else tool(args.typst)
        typst_version(typst)
    except (ManualError, FileNotFoundError) as error:
        print(f"tpp-manual: {error}", file=sys.stderr)
        return 1
    for zip_path in args.zip:
        try:
            pdf, plugin, atak = build(zip_path, typst)
            digest = add(zip_path, pdf)
        except (ManualError, KeyError, zipfile.BadZipFile) as error:
            print(f"{zip_path}: {error}", file=sys.stderr)
            return 1
        print(f"{zip_path}: added {ENTRY} ({len(pdf)} bytes) for {plugin}, ATAK {atak}; zip sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
