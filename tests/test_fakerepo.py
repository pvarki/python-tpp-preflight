import re
import zipfile
from pathlib import Path

import pytest

from tpp_preflight.fakerepo import SDK_FILES, build, line_of, newer_patch, sdk_version, takdev_version


def fake_sdk(root: Path, name: str = "ATAK-CIV-5.6.0.18-SDK") -> Path:
    """A folder with the files an ATAK SDK has, made up: the real ones may not be redistributed."""
    sdk = root / name
    sdk.mkdir()
    with zipfile.ZipFile(sdk / "atak-gradle-takdev.jar", "w") as jar:
        jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\ntakdevVersion: 3.5.3\n")
    for file in set(SDK_FILES) - {"atak-gradle-takdev.jar"}:
        (sdk / file).write_bytes(file.encode())
    return sdk


def test_versions() -> None:
    assert sdk_version(Path("/x/ATAK-CIV-5.8.0.7-SDK")) == "5.8.0.7"
    assert newer_patch("5.6.0.18") == "5.6.0.19"
    assert line_of("5.6.0.18") == "5.6"
    with pytest.raises(ValueError, match="one SDK release"):
        sdk_version(Path("/x/my-sdk"))


def test_takdev_version_needs_the_manifest_entry(tmp_path: Path) -> None:
    jar = tmp_path / "t.jar"
    with zipfile.ZipFile(jar, "w") as archive:
        archive.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
    with pytest.raises(ValueError, match="takdevVersion"):
        takdev_version(jar)


def test_build_publishes_takdev_the_sdk_and_every_rule_group(tmp_path: Path) -> None:
    sdk = fake_sdk(tmp_path)
    repo = tmp_path / "repo"
    assert build(sdk, repo) == ["5.6.0.19"]
    takdev = repo / "com/atakmap/gradle/atak-gradle-takdev/3.5.3/atak-gradle-takdev-3.5.3.jar"
    assert takdev.is_symlink()
    api = repo / "com/atakmap/app/civ/common/api/5.6.0.19/api-5.6.0.19.jar"
    assert api.read_bytes() == b"main.jar"
    listing = (repo / "com/atakmap/app/civ/common/api/maven-metadata.xml").read_text(encoding="utf-8")
    assert "<release>5.6.0.19</release>" in listing and "5.6.0.18" not in listing
    for group in ("release", "sdk", "odk"):
        folder = repo / f"com/atakmap/app/civ/{group}"
        assert (folder / "coreRules/5.6.0.19/coreRules-5.6.0.19.txt").read_bytes() == b"proguard-release-keep.txt"
        assert "<packaging>txt</packaging>" in (folder / "mapping/5.6.0.19/mapping-5.6.0.19.pom").read_text()
        with zipfile.ZipFile(folder / "apk/5.6.0.19/apk-5.6.0.19.jar") as archive:
            assert archive.read("atak.apk") == b"atak.apk"


def test_build_is_rerunnable_and_takes_explicit_versions(tmp_path: Path) -> None:
    sdk = fake_sdk(tmp_path)
    repo = tmp_path / "repo"
    build(sdk, repo)
    assert build(sdk, repo, ["5.6.0.26"]) == ["5.6.0.26"]
    assert (repo / "com/atakmap/app/civ/common/api/5.6.0.26/api-5.6.0.26.jar").exists()


@pytest.mark.parametrize("name", SDK_FILES)
def test_build_refuses_a_folder_that_lacks_an_sdk_file(tmp_path: Path, name: str) -> None:
    sdk = fake_sdk(tmp_path)
    (sdk / name).unlink()
    with pytest.raises(ValueError, match=re.escape(f"lacks {name}")) as refused:
        build(sdk, tmp_path / "repo")
    assert ("add an empty one" in str(refused.value)) == (name == "mapping.txt")
    assert not (tmp_path / "repo").exists()


def test_build_names_every_missing_file(tmp_path: Path) -> None:
    sdk = fake_sdk(tmp_path)
    for name in ("main.jar", "mapping.txt"):
        (sdk / name).unlink()
    with pytest.raises(ValueError, match=r"lacks main\.jar, mapping\.txt"):
        build(sdk, tmp_path / "repo")
