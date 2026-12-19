import hashlib
import re
from collections import defaultdict
from pathlib import Path

from tpp_preflight.fakerepo import SDK_FILES, line_of

PINS = Path(__file__).parents[1] / "atak-sdks.sha256"
LINE = re.compile(r"(?P<hash>[0-9a-f]{64})  ATAK-CIV-(?P<release>\d+\.\d+\.\d+\.\d+)-SDK/(?P<file>[^/\s]+)")


def pinned() -> dict[str, dict[str, str]]:
    """The pins by SDK release, then by file name."""
    releases: dict[str, dict[str, str]] = defaultdict(dict)
    for text in PINS.read_text(encoding="utf-8").splitlines():
        found = LINE.fullmatch(text)
        assert found, f"not a sha256sum line for an SDK file: {text!r}"
        assert found["file"] not in releases[found["release"]], f"pinned twice: {text!r}"
        releases[found["release"]][found["file"]] = found["hash"]
    return releases


def test_every_release_pins_exactly_the_sdk_files() -> None:
    releases = pinned()
    assert releases
    for release, files in releases.items():
        assert sorted(files) == sorted(SDK_FILES), release


def test_each_atak_line_has_one_release() -> None:
    lines = [line_of(release) for release in pinned()]
    assert len(lines) == len(set(lines))


def test_mapping_is_pinned_as_the_empty_file() -> None:
    for files in pinned().values():
        assert files["mapping.txt"] == hashlib.sha256(b"").hexdigest()
