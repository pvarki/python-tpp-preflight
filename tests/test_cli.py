import zipfile
from pathlib import Path

import pytest

from tpp_preflight.cli import arguments, clean, pairs, report, zip_line
from tpp_preflight.tpp import KIT_LIMIT, read_log


def test_arguments_need_a_jdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JAVA_HOME", raising=False)
    with pytest.raises(SystemExit):
        arguments(["plugin", "--sdk", "ATAK-CIV-5.6.0.18-SDK"])


def test_arguments_take_one_sdk_per_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVA_HOME", "/jdk17")
    args = arguments(["plugin", "--sdk", "a", "--sdk", "b", "--ref", "v1.0.9"])
    assert args.sdk == [Path("a"), Path("b")]
    assert args.ref == "v1.0.9"
    assert args.java_home == Path("/jdk17")


def test_report_names_what_decides_the_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    log = (
        "ATAK SDK api: com.atakmap.app.civ.common:api:5.6.0.19\n"
        "  One artifact failed verification: a-1.pom (g:a:1) from repository x\n"
        "> Cannot mutate content repository descriptor 'x' after repository has been used\n"
        "* What went wrong:\nA problem occurred\n> details\n"
    )
    verdict = read_log(log + "pw", "pw", False)
    verdict.pitfalls = ["android.builder.sdkDownload=false: …"]
    report("5.6", verdict, Path("/w/build.log"))
    out = capsys.readouterr().out
    assert "ATAK 5.6: FAIL" in out
    assert "api:5.6.0.19" in out
    assert "password appears" in out
    assert "sdkDownload=false" in out
    assert "cannot re-add" in out
    assert "verification: a-1.pom (g:a:1)" in out
    assert "A problem occurred" in out


def test_report_explains_the_replays_limit(capsys: pytest.CaptureFixture[str]) -> None:
    report("5.8", read_log(f"> {KIT_LIMIT}\n", "pw", True), Path("/w/build.log"))
    out = capsys.readouterr().out
    assert "ATAK 5.8: PASS" in out
    assert "furthest a replay gets" in out


def zip_for(path: Path, properties: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Plugin/gradle.properties", properties)
    return path


def test_arguments_take_a_checkout_or_zips(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVA_HOME", "/jdk17")
    assert arguments(["--zip", "a.zip", "--zip", "b.zip", "--sdk", "s"]).zip == [Path("a.zip"), Path("b.zip")]
    for argv in (["--sdk", "s"], ["plugin", "--zip", "a.zip", "--sdk", "s"]):
        with pytest.raises(SystemExit):
            arguments(argv)


def test_pairs_match_each_zip_to_its_lines_sdk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVA_HOME", "/jdk17")
    z56 = zip_for(tmp_path / "p-atak5.6.zip", "atakVersion=5.6.0\n")
    z58 = zip_for(tmp_path / "p-atak5.8.zip", "pluginVersion=1\natakVersion=5.8.0\n")
    sdks = ["--sdk", "ATAK-CIV-5.6.0.26-SDK", "--sdk", "ATAK-CIV-5.8.0.8-SDK"]
    args = arguments(["--zip", str(z58), "--zip", str(z56), *sdks])
    assert pairs(args) == [(Path("ATAK-CIV-5.8.0.8-SDK"), z58), (Path("ATAK-CIV-5.6.0.26-SDK"), z56)]
    assert pairs(arguments(["plugin", *sdks])) == [(Path(s), None) for s in sdks[1::2]]
    z57 = zip_for(tmp_path / "p-atak5.7.zip", "atakVersion=5.7.0\n")
    with pytest.raises(ValueError, match="no --sdk is for that line"):
        pairs(arguments(["--zip", str(z57), *sdks]))


def test_zip_line_needs_atak_version(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no atakVersion"):
        zip_line(zip_for(tmp_path / "p.zip", "pluginVersion=1\n"))
    path = tmp_path / "flat.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("gradle.properties", "atakVersion=5.6.0\n")
    with pytest.raises(ValueError, match="no gradle.properties under its root folder"):
        zip_line(path)


def test_arguments_clean_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVA_HOME", "/jdk17")
    assert not arguments(["plugin", "--sdk", "s"]).clean
    assert arguments(["plugin", "--sdk", "s", "--clean"]).clean


def test_clean_keeps_the_logs_and_what_links_point_to(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sdk_file = tmp_path / "sdk" / "main.jar"
    sdk_file.parent.mkdir()
    sdk_file.write_text("jar")
    work = tmp_path / "5.9"
    (work / "gradle-home" / "caches").mkdir(parents=True)
    (work / "gradle-home" / "caches" / "big.bin").write_text("x")
    (work / "plugin" / "app").mkdir(parents=True)
    (work / "tak-repo").mkdir()
    (work / "tak-repo" / "main.jar").symlink_to(sdk_file)
    (work / "build.log").write_text("log")
    (work / "tak-repo.log").write_text("log")
    (work / "stray.txt").write_text("x")
    clean(work)
    assert sorted(p.name for p in work.iterdir()) == ["build.log", "tak-repo.log"]
    assert sdk_file.read_text() == "jar"
    assert "GiB free" in capsys.readouterr().out
