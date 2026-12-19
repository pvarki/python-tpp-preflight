"""POMs as TAK's mirror serves them.

TAK's Artifactory virtual repository applies its default "cleanup repository references in POMs" policy (discard
active references): it removes <repositories> and <pluginRepositories> declared under <project>, or under a profile
that is active by default, even when they are empty. Such a POM's bytes then match no published copy.
"""

import re

# Parsed only after declares_repositories refuses any DTD, which every XML entity attack needs.
import xml.etree.ElementTree as ET  # nosec B405
from collections.abc import Iterator
from dataclasses import dataclass

REFERENCE_TAGS = ("repositories", "pluginRepositories")
_COMPONENT = re.compile(r'<component group="([^"]+)" name="([^"]+)" version="([^"]+)">(.*?)</component>', re.DOTALL)
_BLOCK = re.compile(r"\s*<(repositories|pluginRepositories)>.*?</\1>", re.DOTALL)


@dataclass(frozen=True)
class Coordinates:
    """A Maven module version."""

    group: str
    name: str
    version: str

    def path(self, extension: str) -> str:
        """The file's path in a Maven repository layout."""
        return f"{self.group.replace('.', '/')}/{self.name}/{self.version}/{self.name}-{self.version}.{extension}"

    def __str__(self) -> str:
        return f"{self.group}:{self.name}:{self.version}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def declares_repositories(pom: bytes) -> bool:
    """True when TAK's mirror would rewrite this POM."""
    if b"<!DOCTYPE" in pom or b"<!ENTITY" in pom:
        raise ValueError("a POM with a DTD: refused, as no POM needs one")
    root = ET.fromstring(pom)  # noqa: S314 # nosec B314
    if any(_local(child.tag) in REFERENCE_TAGS for child in root):
        return True
    for element in root:
        if _local(element.tag) != "profiles":
            continue
        for profile in element:
            active = any(
                _local(e.tag) == "activeByDefault" and (e.text or "").strip() == "true" for e in profile.iter()
            )
            if active and any(_local(child.tag) in REFERENCE_TAGS for child in profile):
                return True
    return False


def strip_repositories(pom: str) -> str:
    """The POM with its repository references removed, as the mirror serves it (bytes differ from Artifactory's)."""
    return _BLOCK.sub("", pom)


def poms_in_metadata(metadata: str) -> Iterator[Coordinates]:
    """Each module version whose POM gradle/verification-metadata.xml lists."""
    for group, name, version, body in _COMPONENT.findall(metadata):
        if f'name="{name}-{version}.pom"' in body:
            yield Coordinates(group, name, version)
