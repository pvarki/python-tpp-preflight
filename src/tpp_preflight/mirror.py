"""A file repository that stands in for TAK's mirror: the plugin's rewritten POMs, as the mirror serves them."""

import re
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from tpp_preflight.poms import Coordinates, declares_repositories, poms_in_metadata, strip_repositories

# The Gradle Plugin Portal holds the plugin markers, which neither Maven repository has.
UPSTREAMS = (
    "https://repo.maven.apache.org/maven2/",
    "https://dl.google.com/dl/android/maven2/",
    "https://plugins.gradle.org/m2/",
)
UNKNOWN = "is in neither Maven Central, Google Maven nor the Gradle Plugin Portal; check it by hand"

Fetch = Callable[[str], bytes | None]


def fetch_upstream(path: str) -> bytes | None:
    """The file from the first upstream that has it, or None when none has it."""
    for base in UPSTREAMS:
        try:
            # Only the fixed https hosts in UPSTREAMS; the path comes from the plugin's verification metadata.
            with urllib.request.urlopen(base + path, timeout=60) as response:  # noqa: S310 # nosec B310
                data: bytes = response.read()
                return data
        except OSError:
            continue
    return None


def rewritten(poms: Iterable[Coordinates], fetch: Fetch) -> tuple[dict[Coordinates, bytes], list[Coordinates]]:
    """The POMs the mirror rewrites, with their upstream bytes, and the ones no upstream had (those cannot be judged)."""
    hits: dict[Coordinates, bytes] = {}
    missing: list[Coordinates] = []
    for coordinates in poms:
        data = fetch(coordinates.path("pom"))
        if data is None:
            missing.append(coordinates)
        elif declares_repositories(data):
            hits[coordinates] = data
    return hits, missing


def build(metadata: Path, out: Path, fetch: Fetch = fetch_upstream) -> tuple[list[Coordinates], list[Coordinates]]:
    """Write the stripped POMs (and their modules' jars) under `out`; return what was rewritten and what was missing."""
    hits, missing = rewritten(poms_in_metadata(metadata.read_text(encoding="utf-8")), fetch)
    for coordinates, pom in hits.items():
        text = pom.decode("utf-8")
        target = out / coordinates.path("pom")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(strip_repositories(text), encoding="utf-8")
        if not re.search(r"<packaging>\s*pom\s*</packaging>", text):
            jar = fetch(coordinates.path("jar"))
            if jar is not None:
                (out / coordinates.path("jar")).write_bytes(jar)
    return list(hits), missing
