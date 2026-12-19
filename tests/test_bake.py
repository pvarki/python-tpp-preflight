import subprocess
import zipfile
from pathlib import Path

import pytest

from tpp_preflight.bake import bake, set_line, tool, unpack


def git(repo: Path, *args: str) -> None:
    subprocess.run([tool("git"), "-C", str(repo), *args], check=True, capture_output=True)  # noqa: S603


def test_set_line() -> None:
    assert set_line("a=1\natakVersion=5.6.0\nb=2\n", "5.8") == "a=1\natakVersion=5.8.0\nb=2\n"
    with pytest.raises(ValueError, match="atakVersion"):
        set_line("a=1\n", "5.8")


def test_tool_names_a_missing_program() -> None:
    with pytest.raises(FileNotFoundError):
        tool("no-such-program-tpp-preflight")


def test_bake_extracts_the_commit_for_the_line(tmp_path: Path) -> None:
    repo = tmp_path / "plugin"
    (repo / "core/src/probe").mkdir(parents=True)
    (repo / "gradle.properties").write_text("atakVersion=5.6.0\npluginVersion=1.0.0\n", encoding="utf-8")
    (repo / "core/src/probe/Probe.kt").write_text("object Probe\n", encoding="utf-8")
    (repo / ".gitattributes").write_text("/core/src/probe export-ignore\n", encoding="utf-8")
    git(repo.parent, "init", "-q", str(repo))
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init")
    (repo / "gradle.properties").write_text("atakVersion=5.6.0\nuncommitted=1\n", encoding="utf-8")
    tree = bake(repo, "HEAD", "5.8", tmp_path / "out")
    assert (tree / "gradle.properties").read_text(encoding="utf-8") == "atakVersion=5.8.0\npluginVersion=1.0.0\n"
    assert not (tree / "core/src/probe").exists()


def test_unpack_keeps_the_modes_git_archive_recorded(tmp_path: Path) -> None:
    path = tmp_path / "plugin.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, mode in (("Plugin/gradlew", 0o100755), ("Plugin/app/build.gradle.kts", 0o100644)):
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            archive.writestr(info, "x")
        archive.writestr("Plugin/docs/", "")
    tree = unpack(path, tmp_path / "out")
    assert tree == tmp_path / "out/Plugin"
    assert (tree / "gradlew").stat().st_mode & 0o777 == 0o755
    assert (tree / "app/build.gradle.kts").stat().st_mode & 0o777 == 0o644
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("Other/file", "x")
    with pytest.raises(ValueError, match="one root folder"):
        unpack(path, tmp_path / "out")
