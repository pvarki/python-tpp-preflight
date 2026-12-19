"""The source tree TPP builds: `git archive` of a commit with atakVersion set to one ATAK line, or the zip itself.

The first is what the plugin's release workflow zips for that line, without POINT_OF_CONTACT.txt, which no build reads.
The second is the zip as it goes to TPP, with whatever was added to it after the release, such as the user manual.
"""

import re
import shutil

# The tool replays a build: it runs git, openssl, keytool and Gradle, each with a fixed argument list and no shell.
import subprocess  # nosec B404
import tarfile
import tempfile
import zipfile
from pathlib import Path


def tool(name: str) -> str:
    """The full path of a program the replay runs."""
    found = shutil.which(name)
    if found is None:
        raise FileNotFoundError(f"{name} is not on PATH")
    return found


def set_line(properties: str, line: str) -> str:
    """gradle.properties with atakVersion set to the line's .0 release, as the release workflow does."""
    if not re.search(r"^atakVersion=", properties, re.MULTILINE):
        raise ValueError("gradle.properties has no atakVersion line")
    return re.sub(r"^atakVersion=.*$", f"atakVersion={line}.0", properties, flags=re.MULTILINE)


def bake(checkout: Path, ref: str, line: str, out: Path) -> Path:
    """Extract `ref` (honouring export-ignore) into a fresh `out`, for ATAK `line`; return the tree."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    with tempfile.TemporaryFile() as archive:
        # ref names a commit in the developer's own checkout.
        subprocess.run(  # noqa: S603 # nosec B603
            [tool("git"), "-C", str(checkout), "archive", "--format=tar", ref],
            stdout=archive,
            check=True,
        )
        archive.seek(0)
        with tarfile.open(fileobj=archive) as tar:
            tar.extractall(out, filter="data")
    properties = out / "gradle.properties"
    properties.write_text(set_line(properties.read_text(encoding="utf-8"), line), encoding="utf-8")
    return out


def unpack(zip_path: Path, out: Path) -> Path:
    """Extract a TPP source zip into a fresh `out`, with the file modes `git archive` recorded; return its root folder."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        roots = {name.split("/", 1)[0] for name in names}
        if len(roots) != 1 or not all("/" in name for name in names):
            raise ValueError(f"{zip_path}: the zip must hold one root folder, as TPP requires")
        for info in archive.infolist():
            path = Path(archive.extract(info, out))
            mode = (info.external_attr >> 16) & 0o777
            if mode and not info.is_dir():
                path.chmod(mode)
    return out / roots.pop()
