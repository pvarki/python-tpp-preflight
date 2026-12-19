"""tpp-check: what TPP will refuse or flag in a plugin's checkout, found without a build, on any OS.

- POM trust: each POM gradle/verification-metadata.xml lists that TAK's mirror rewrites (poms.py) needs a trust entry,
  or the build stops at dependency verification on TPP while it passes locally. The upstream POMs are read from
  Maven Central, Google Maven and the Gradle Plugin Portal; no Gradle cache or ATAK SDK is needed.
- Fortify: known false positives in TPP's Fortify report, printed as hints that do not fail the check: a string
  constant whose name says password, read as a hard-coded password although it holds a preference key, and a //
  comment that says secret (`pragma: allowlist secret` among them), read as a password in a comment.
"""

import argparse
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tpp_preflight.mirror import UNKNOWN, Fetch, fetch_upstream, rewritten
from tpp_preflight.poms import Coordinates, poms_in_metadata

REASON = "TPP mirror strips its repositories"
METADATA = Path("gradle/verification-metadata.xml")
#: The plugin's own sources, where TPP's report showed these false positives.
SOURCES = ("*.kt", "*.java")
_TRUST = re.compile(r"<trust\s([^>]*?)/?>")
_ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')
_PASSWORD_CONSTANT = re.compile(
    r"\b(?:val|var|String)\s+(\w*(?:password|passwd|pwd)\w*)\s*(?::\s*String\s*)?=\s*\"", re.IGNORECASE
)
_SECRET_COMMENT = re.compile(r"//.*\bsecrets?\b", re.IGNORECASE)


@dataclass(frozen=True)
class Trust:
    """One <trust> entry of verification-metadata.xml's <trusted-artifacts>."""

    attributes: dict[str, str]

    def covers(self, coordinates: Coordinates, file: str) -> bool:
        """Whether Gradle trusts this file of this module version under this entry."""
        wanted = {"group": coordinates.group, "name": coordinates.name, "version": coordinates.version, "file": file}
        regex = self.attributes.get("regex") == "true"
        for key, value in self.attributes.items():
            if key not in wanted:
                continue
            if not (re.fullmatch(value, wanted[key]) if regex else value == wanted[key]):
                return False
        return any(key in wanted for key in self.attributes)


def trusts(metadata: str) -> list[Trust]:
    """The trust entries under <trusted-artifacts>."""
    section = re.search(r"<trusted-artifacts>(.*?)</trusted-artifacts>", metadata, re.DOTALL)
    if section is None:
        return []
    return [Trust(dict(_ATTRIBUTE.findall(match))) for match in _TRUST.findall(section.group(1))]


def trust_line(coordinates: Coordinates) -> str:
    """The trust entry for one rewritten POM: that exact file, and nothing wider."""
    file = f"{coordinates.name}-{coordinates.version}.pom"
    return (
        f'<trust group="{coordinates.group}" name="{coordinates.name}" version="{coordinates.version}" '
        f'file="{file}" reason="{REASON}"/>'
    )


def untrusted_poms(metadata: str, fetch: Fetch) -> tuple[list[Coordinates], list[Coordinates]]:
    """The rewritten POMs no trust entry covers, and the POMs no upstream had (those cannot be judged)."""
    entries = trusts(metadata)
    hits, missing = rewritten(poms_in_metadata(metadata), fetch)
    untrusted = [c for c in hits if not any(entry.covers(c, f"{c.name}-{c.version}.pom") for entry in entries)]
    return sorted(untrusted, key=str), missing


def fortify_hints(checkout: Path) -> Iterator[str]:
    """`path:line: finding` for each line Fortify is known to flag, in the plugin's own sources."""
    for pattern in SOURCES:
        for path in sorted(checkout.rglob(pattern)):
            if any(part.startswith(".") or part == "build" for part in path.relative_to(checkout).parts):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                where = f"{path.relative_to(checkout).as_posix()}:{number}"
                if match := _PASSWORD_CONSTANT.search(line):
                    yield f"{where}: {match.group(1)} reads as a hard-coded password; name it for what it holds"
                if _SECRET_COMMENT.search(line):
                    yield f"{where}: a comment that says secret reads as a password in a comment"


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-check", description=__doc__)
    parser.add_argument("checkout", type=Path, help="the plugin's checkout")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, fetch: Fetch = fetch_upstream) -> int:
    args = arguments(argv)
    metadata = args.checkout / METADATA
    if not metadata.is_file():
        print(f"tpp-check: {metadata} is missing", file=sys.stderr)
        return 1
    untrusted, missing = untrusted_poms(metadata.read_text(encoding="utf-8"), fetch)
    for coordinates in untrusted:
        print(f"untrusted: {coordinates} is rewritten by TPP's mirror; add under <trusted-artifacts>:")
        print(f"  {trust_line(coordinates)}")
    for coordinates in missing:
        print(f"unknown: {coordinates}.pom {UNKNOWN}")
    for hint in fortify_hints(args.checkout):
        print(f"fortify: {hint}")
    print(f"tpp-check: {len(untrusted)} POM trust lines missing")
    return 1 if untrusted else 0


if __name__ == "__main__":
    sys.exit(main())
