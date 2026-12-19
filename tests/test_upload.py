import json
import re
import sys
import zipfile
from pathlib import Path

import pytest

from tpp_preflight import upload
from tpp_preflight.upload import (
    UploadError,
    aapt2_name,
    arguments,
    expand,
    find_aapt2,
    is_debuggable,
    main,
    parse_badging,
    parse_line,
    root_of,
    run,
    version_key,
)

MATRIX = "fi.opendefence.atak.matrix"
REPO = "pvarki/atak-kotlin-opendefence-matrix-plugin"
BADGING = (
    "package: name='fi.opendefence.atak.matrix' versionCode='506010010' versionName='1.0.10+261027' "
    "platformBuildVersionName='16' platformBuildVersionCode='36' compileSdkVersion='36' "
    "compileSdkVersionCodename='16'\nminSdkVersion:'28'\n"
)
XMLTREE = """\
        A: http://schemas.android.com/apk/res/android:dataExtractionRules(0x0101063e)=@0x7f080000
          E: meta-data (line=30)
            A: http://schemas.android.com/apk/res/android:name(0x01010003)="app_desc" (Raw: "app_desc")
            A: http://schemas.android.com/apk/res/android:value(0x01010024)="OpenDefence" (Raw: "OpenDefence")
          E: meta-data (line=36)
            A: http://schemas.android.com/apk/res/android:name(0x01010003)="plugin-api" (Raw: "plugin-api")
            A: http://schemas.android.com/apk/res/android:value(0x01010024)="com.atakmap.app@5.6.0.CIV" \
(Raw: "com.atakmap.app@5.6.0.CIV")
"""
ASSETS = [
    "atak-kotlin-opendefence-matrix-plugin-1.0.10-261027-changelog.md",
    "OpenDefenceMatrix-1.0.10+261027-atak5.6.zip",
    "OpenDefenceMatrix-1.0.10+261027-atak5.8.zip",
    "sbom-1.0.10.json",
]


class Fake:
    """Stands in for aapt2 and gh. A fake APK holds `<package> <version> <line>` as text, and `debug` for a debug build.

    Only the repositories in `workflows` have signed_build.yml. A release is a pre-release unless it is in `published`.
    """

    def __init__(self, releases: dict[tuple[str, str], list[str]], workflows: set[str] | None = None) -> None:
        self.releases = releases
        self.workflows = {REPO} if workflows is None else workflows
        self.published: set[tuple[str, str]] = set()
        self.calls: list[list[str]] = []
        self.uploaded: dict[str, bytes] = {}

    def __call__(self, command: list[str]) -> str:
        self.calls.append(command)
        if Path(command[0]).stem == "aapt2":
            package, version, line, *flags = Path(command[-1]).read_text(encoding="utf-8").split()
            if command[1:3] == ["dump", "badging"]:
                debug = "application-debuggable\n" if "debug" in flags else ""
                return f"package: name='{package}' versionCode='1' versionName='{version}'\n{debug}"
            return (
                '            A: http://schemas.android.com/apk/res/android:name(0x01010003)="plugin-api"\n'
                "            A: http://schemas.android.com/apk/res/android:value(0x01010024)="
                f'"com.atakmap.app@{line}.0.CIV"\n'
            )
        if command[:3] == ["gh", "workflow", "view"]:
            if command[5] not in self.workflows:
                raise UploadError(f"gh workflow view failed: HTTP 404: workflow {command[3]} not found")
            return ""
        if command[:3] == ["gh", "release", "view"]:
            if (command[5], command[3]) not in self.releases:
                raise UploadError("gh release view failed: release not found")
            key = (command[5], command[3])
            assets = [{"name": name, "size": 1} for name in self.releases[key]]
            return json.dumps({"assets": assets, "isPrerelease": key not in self.published})
        if command[:3] == ["gh", "release", "upload"]:
            self.uploaded[Path(command[4]).name] = Path(command[4]).read_bytes()
        return ""

    def gh(self) -> list[list[str]]:
        return [c for c in self.calls if c[0] == "gh"]

    def changes(self) -> list[list[str]]:
        return [c for c in self.gh() if c[2] in ("upload", "run")]


def fake_apk(
    path: Path, package: str = MATRIX, version: str = "1.0.10+261027", line: str = "5.6", debug: bool = False
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{package} {version} {line}{' debug' if debug else ''}", encoding="utf-8")
    return path


def sdk(tmp_path: Path) -> Path:
    (tmp_path / "sdk/build-tools/37.0.0").mkdir(parents=True)
    (tmp_path / "sdk/build-tools/37.0.0" / aapt2_name()).write_bytes(b"")
    return tmp_path / "sdk"


def installed(monkeypatch: pytest.MonkeyPatch) -> Fake:
    fake = Fake({(REPO, "v1.0.10+261027"): ASSETS})
    monkeypatch.setattr(upload, "run", fake)
    return fake


def test_badging_names_package_and_version() -> None:
    assert parse_badging(BADGING) == (MATRIX, "1.0.10+261027")


def test_badging_without_a_package_line() -> None:
    with pytest.raises(UploadError, match="no package name"):
        parse_badging("minSdkVersion:'28'\n")
    with pytest.raises(UploadError, match="no package name"):
        parse_badging("package: name='a.b' versionCode='1'\n")


def test_badging_says_whether_the_apk_is_a_debug_build() -> None:
    assert not is_debuggable(BADGING)
    assert is_debuggable(BADGING + "application-debuggable\nuses-permission: name='android.permission.INTERNET'\n")


def test_xmltree_names_the_line_after_another_meta_data() -> None:
    assert parse_line(XMLTREE) == "5.6"


def test_xmltree_refuses_a_value_that_is_not_a_civ_release() -> None:
    bad = XMLTREE.replace("5.6.0.CIV", "5.6.0.GOV")
    with pytest.raises(UploadError, match=r"plugin-api is 'com.atakmap.app@5.6.0.GOV'"):
        parse_line(bad)


def test_xmltree_without_plugin_api() -> None:
    other = XMLTREE.replace('"plugin-api"', '"other"')
    with pytest.raises(UploadError, match="no plugin-api"):
        parse_line(other)
    # a plugin-api name with no value of its own must not take the next element's value
    nameless = (
        '  E: meta-data\n    A: x:name(0x01010003)="plugin-api"\n'
        '  E: meta-data\n    A: x:value(0x01010024)="com.atakmap.app@5.6.0.CIV"\n'
    )
    with pytest.raises(UploadError, match="no plugin-api"):
        parse_line(nameless)


def test_versions_compare_as_numbers() -> None:
    assert version_key("37.0.0") > version_key("36.1.0") > version_key("36.0.0") > version_key("9.0.0")


def test_aapt2_comes_from_the_highest_build_tools(tmp_path: Path) -> None:
    for version in ("9.0.0", "36.1.0", "37.0.0"):
        (tmp_path / "build-tools" / version).mkdir(parents=True)
        (tmp_path / "build-tools" / version / aapt2_name()).write_bytes(b"")
    (tmp_path / "build-tools/38.0.0").mkdir()
    assert find_aapt2(tmp_path) == tmp_path / "build-tools/37.0.0" / aapt2_name()


def test_aapt2_on_windows_is_aapt2_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tpp_preflight.upload.os.name", "nt")
    (tmp_path / "build-tools/36.0.0").mkdir(parents=True)
    (tmp_path / "build-tools/36.0.0/aapt2.exe").write_bytes(b"")
    (tmp_path / "build-tools/37.0.0").mkdir()
    (tmp_path / "build-tools/37.0.0/aapt2").write_bytes(b"")  # a Linux build-tools copy: not runnable on Windows
    assert find_aapt2(tmp_path) == tmp_path / "build-tools/36.0.0/aapt2.exe"


def test_aapt2_missing_names_the_folder(tmp_path: Path) -> None:
    (tmp_path / "build-tools/36.0.0").mkdir(parents=True)
    with pytest.raises(UploadError, match=re.escape(str(tmp_path / "build-tools"))):
        find_aapt2(tmp_path)


def test_expand_takes_an_apk_a_folder_and_a_zip(tmp_path: Path) -> None:
    single = fake_apk(tmp_path / "in/one.apk")
    nested = fake_apk(tmp_path / "folder/sub/two.apk")
    (tmp_path / "folder/log.txt").write_text("not an apk", encoding="utf-8")
    archive = tmp_path / "drive.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("odmatrix-atak56/app-civ-release-unsigned.apk", "A")
        zipped.writestr("odmatrix-atak56/build.log", "log")
        zipped.writestr("odmatrix-atak56/sbom/", "")
    work = tmp_path / "work"
    work.mkdir()
    apks, errors = expand([single, tmp_path / "folder", archive], work)
    assert errors == []
    assert [a.source for a in apks[:2]] == [str(single), str(nested)]
    zipped_apk = apks[2]
    assert zipped_apk.source == f"{archive}:odmatrix-atak56/app-civ-release-unsigned.apk"
    assert zipped_apk.path.name == "app-civ-release-unsigned.apk"
    assert zipped_apk.path.parent.parent == work
    assert zipped_apk.path.read_text(encoding="utf-8") == "A"


def test_expand_extracts_a_zip_member_by_its_base_name_only(tmp_path: Path) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("../evil.apk", "E")
        zipped.writestr("..\\windows.apk", "W")
        zipped.writestr("a/app.apk", "1")
        zipped.writestr("b/app.apk", "2")
    work = tmp_path / "work"
    work.mkdir()
    apks, errors = expand([archive], work)
    assert errors == []
    assert [a.path.name for a in apks] == ["evil.apk", "windows.apk", "app.apk", "app.apk"]
    assert all(a.path.parent.parent == work for a in apks)
    assert not (tmp_path / "evil.apk").exists()
    assert [a.path.read_text(encoding="utf-8") for a in apks[2:]] == ["1", "2"]


def test_expand_reports_each_path_that_holds_no_apk(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    text = tmp_path / "notes.txt"
    text.write_text("x", encoding="utf-8")
    broken = tmp_path / "broken.zip"
    broken.write_text("not a zip", encoding="utf-8")
    no_apk = tmp_path / "none.zip"
    with zipfile.ZipFile(no_apk, "w") as zipped:
        zipped.writestr("build.log", "log")
    apks, errors = expand([empty, broken, tmp_path / "missing.apk", no_apk], tmp_path)
    assert apks == []
    assert errors == [
        f"{empty}: no .apk file in it",
        f"{broken}: not a zip file",
        f"{tmp_path / 'missing.apk'}: no such file or folder",
        f"{no_apk}: no .apk file in it",
    ]


def test_expand_takes_a_file_named_on_purpose_whatever_its_name(tmp_path: Path) -> None:
    renamed = tmp_path / "odmatrix-1.0.10-atak58"
    renamed.write_text("x", encoding="utf-8")
    apks, errors = expand([renamed], tmp_path)
    assert [a.path for a in apks] == [renamed]
    assert errors == []


def test_root_comes_from_the_zip_of_that_line() -> None:
    assert root_of(ASSETS, REPO, "v1.0.10+261027", "1.0.10+261027", "5.6") == "OpenDefenceMatrix"
    assert root_of(ASSETS, REPO, "v1.0.10+261027", "1.0.10+261027", "5.8") == "OpenDefenceMatrix"


def test_root_errors() -> None:
    with pytest.raises(UploadError, match=r"release v1.0.10\+261027 in .* has no ATAK 5.7 zip"):
        root_of(ASSETS, REPO, "v1.0.10+261027", "1.0.10+261027", "5.7")
    with pytest.raises(UploadError, match="has no ATAK 5.6 zip"):
        root_of(["-1.0.10+261027-atak5.6.zip"], REPO, "v1.0.10+261027", "1.0.10+261027", "5.6")
    with pytest.raises(UploadError, match="several ATAK 5.6 zips: A, B"):
        root_of(["A-1.0-atak5.6.zip", "B-1.0-atak5.6.zip"], REPO, "v1.0", "1.0", "5.6")
    with pytest.raises(UploadError, match="not usable in a file name"):
        root_of(["a b-1.0-atak5.6.zip"], REPO, "v1.0", "1.0", "5.6")


def test_plan_refuses_an_unknown_package_before_any_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    good = fake_apk(tmp_path / "good.apk")
    stranger = fake_apk(tmp_path / "stranger.apk", package="com.example.other", line="5.8")
    assert main(["--android-home", str(sdk(tmp_path)), str(good), str(stranger)]) == 1
    assert "stranger.apk: no repository is known for package com.example.other" in capsys.readouterr().err
    assert fake.changes() == []


def test_repo_option_covers_an_unknown_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = installed(monkeypatch)
    stranger = fake_apk(tmp_path / "stranger.apk", package="com.example.other")
    assert main(["--dry-run", "--repo", REPO, "--android-home", str(sdk(tmp_path)), str(stranger)]) == 0
    assert fake.gh() == [
        ["gh", "workflow", "view", "signed_build.yml", "--repo", REPO],
        ["gh", "release", "view", "v1.0.10+261027", "--repo", REPO, "--json", "assets,isPrerelease"],
    ]


def test_plan_refuses_a_bad_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    apk = fake_apk(tmp_path / "debug.apk", version="1.0.10-SNAPSHOT")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "versionName '1.0.10-SNAPSHOT' is not major.minor.patch+yymmdd" in capsys.readouterr().err
    assert fake.gh() == []


def test_plan_refuses_a_release_with_no_zip_for_the_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed(monkeypatch)
    apk = fake_apk(tmp_path / "a.apk", line="5.7")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "has no ATAK 5.7 zip" in capsys.readouterr().err


def test_plan_refuses_a_missing_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installed(monkeypatch)
    apk = fake_apk(tmp_path / "a.apk", version="1.0.11+261028")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "release not found" in capsys.readouterr().err


def test_plan_refuses_a_repository_without_the_workflow_before_any_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    fake.workflows = set()
    first = fake_apk(tmp_path / "56/app.apk", line="5.6")
    second = fake_apk(tmp_path / "58/app.apk", line="5.8")
    android = str(sdk(tmp_path))
    for extra in ([], ["--dry-run"]):
        fake.calls.clear()
        assert main([*extra, "--android-home", android, str(first), str(second)]) == 1
        err = capsys.readouterr().err.splitlines()
        assert len(err) == 2
        assert all(f"cannot start signed_build.yml in {REPO}: gh workflow view failed: HTTP 404" in e for e in err)
        assert [c[:3] for c in fake.gh()] == [["gh", "workflow", "view"]]
        assert fake.changes() == []


def test_plan_refuses_a_debug_build_before_reading_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    good = fake_apk(tmp_path / "good.apk", line="5.8")
    debug = fake_apk(tmp_path / "debug.apk", debug=True)
    assert main(["--android-home", str(sdk(tmp_path)), str(debug), str(good)]) == 1
    assert f"{debug}: it is a debug build, not one TPP signed" in capsys.readouterr().err
    assert fake.changes() == []


def test_plan_refuses_a_release_that_is_not_a_pre_release_before_any_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    fake.published.add((REPO, "v1.0.10+261027"))
    apk = fake_apk(tmp_path / "a.apk")
    android = str(sdk(tmp_path))
    for extra in ([], ["--dry-run"]):
        assert main([*extra, "--android-home", android, str(apk)]) == 1
        err = capsys.readouterr().err
        assert f"{apk}: release v1.0.10+261027 in {REPO} is not a pre-release" in err
        assert "--allow-full-release" in err
    assert fake.changes() == []


def test_a_full_release_takes_an_apk_when_told_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    fake.published.add((REPO, "v1.0.10+261027"))
    apk = fake_apk(tmp_path / "a.apk")
    assert main(["--allow-full-release", "--android-home", str(sdk(tmp_path)), str(apk)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"{apk} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.6.apk (not a pre-release)"
    )
    assert [c[:3] for c in fake.changes()] == [["gh", "release", "upload"], ["gh", "workflow", "run"]]


def test_the_plan_says_when_an_upload_replaces_an_asset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    fake.releases[(REPO, "v1.0.10+261027")] = [*ASSETS, "OpenDefenceMatrix-1.0.10+261027-atak5.6.apk"]
    first = fake_apk(tmp_path / "56/app.apk", line="5.6")
    second = fake_apk(tmp_path / "58/app.apk", line="5.8")
    android = str(sdk(tmp_path))
    assert main(["--dry-run", "--android-home", android, str(first), str(second)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Dry run: nothing uploaded.",
        (
            f"{first} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.6.apk "
            "(replaces the asset of that name)"
        ),
        f"{second} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.8.apk",
    ]
    fake.published.add((REPO, "v1.0.10+261027"))
    assert main(["--dry-run", "--allow-full-release", "--android-home", android, str(first)]) == 0
    assert capsys.readouterr().out.splitlines()[1] == (
        f"{first} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.6.apk "
        "(not a pre-release, replaces the asset of that name)"
    )


def test_plan_refuses_output_from_gh_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    said = [""]

    def odd(command: list[str]) -> str:
        return said[0] if command[:3] == ["gh", "release", "view"] else fake(command)

    monkeypatch.setattr(upload, "run", odd)
    apk = fake_apk(tmp_path / "a.apk")
    android = str(sdk(tmp_path))
    for said[0] in ("", "[]", '{"assets": [{"size": 1}], "isPrerelease": true}', '{"assets": []}'):
        assert main(["--dry-run", "--android-home", android, str(apk)]) == 1
        assert f"gh release view gave no assets and isPrerelease for v1.0.10+261027 in {REPO}" in (
            capsys.readouterr().err
        )
    # anything but a plain true counts as published
    said[0] = '{"assets": [{"name": "OpenDefenceMatrix-1.0.10+261027-atak5.6.zip"}], "isPrerelease": "true"}'
    assert main(["--dry-run", "--android-home", android, str(apk)]) == 1
    assert "is not a pre-release" in capsys.readouterr().err


def test_plan_refuses_two_apks_for_the_same_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    one = fake_apk(tmp_path / "one/app.apk")
    two = fake_apk(tmp_path / "two/app.apk")
    other = fake_apk(tmp_path / "three/app.apk", line="5.8")
    assert main(["--android-home", str(sdk(tmp_path)), str(one), str(other), str(two)]) == 1
    err = capsys.readouterr().err
    assert f"{two} and {one} are both ATAK 5.6 for {REPO} v1.0.10+261027" in err
    assert fake.changes() == []


def test_a_path_that_holds_no_apk_refuses_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    good = fake_apk(tmp_path / "good.apk")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["--android-home", str(sdk(tmp_path)), str(good), str(empty)]) == 1
    assert f"tpp-upload: {empty}: no .apk file in it" in capsys.readouterr().err
    assert fake.changes() == []


def test_dry_run_reads_releases_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    first = fake_apk(tmp_path / "56/app.apk", line="5.6")
    second = fake_apk(tmp_path / "58/app.apk", line="5.8")
    assert main(["--dry-run", "--android-home", str(sdk(tmp_path)), str(tmp_path / "56"), str(second)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Dry run: nothing uploaded.",
        f"{first} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.6.apk",
        f"{second} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.8.apk",
    ]
    assert [c[:3] for c in fake.gh()] == [["gh", "workflow", "view"], ["gh", "release", "view"]]


def test_a_real_run_uploads_each_apk_then_starts_the_workflow_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)
    first = fake_apk(tmp_path / "56/app.apk", line="5.6")
    second = fake_apk(tmp_path / "58/app.apk", line="5.8")
    assert main(["--android-home", str(sdk(tmp_path)), str(first), str(second)]) == 0
    calls = fake.gh()
    assert [c[:3] for c in calls] == [
        ["gh", "workflow", "view"],
        ["gh", "release", "view"],
        ["gh", "release", "view"],  # read again right before the uploads
        ["gh", "release", "upload"],
        ["gh", "release", "upload"],
        ["gh", "workflow", "run"],
    ]
    assert [Path(c[4]).name for c in calls[3:5]] == [
        "OpenDefenceMatrix-1.0.10+261027-atak5.6.apk",
        "OpenDefenceMatrix-1.0.10+261027-atak5.8.apk",
    ]
    assert all(
        c[:4] == ["gh", "release", "upload", "v1.0.10+261027"] and c[5:] == ["--repo", REPO, "--clobber"]
        for c in calls[3:5]
    )
    assert calls[5] == ["gh", "workflow", "run", "signed_build.yml", "--repo", REPO, "-f", "tag=v1.0.10+261027"]
    assert fake.uploaded == {
        "OpenDefenceMatrix-1.0.10+261027-atak5.6.apk": first.read_bytes(),
        "OpenDefenceMatrix-1.0.10+261027-atak5.8.apk": second.read_bytes(),
    }
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"{first} -> {REPO} v1.0.10+261027 OpenDefenceMatrix-1.0.10+261027-atak5.6.apk"
    assert out[-1] == (
        f"Started signed_build.yml for v1.0.10+261027: https://github.com/{REPO}/actions/workflows/signed_build.yml"
    )
    assert len(out) == 3


def test_a_release_published_after_the_plan_takes_no_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)

    def promoting(command: list[str]) -> str:  # signed_build.yml publishes the release right after the plan's read
        said = fake(command)
        if command[:3] == ["gh", "release", "view"]:
            fake.published.add((REPO, "v1.0.10+261027"))
        return said

    monkeypatch.setattr(upload, "run", promoting)
    apk = fake_apk(tmp_path / "a.apk")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "was published after the plan read it" in capsys.readouterr().err
    assert fake.changes() == []


def test_one_release_published_after_the_plan_stops_the_whole_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    older = [name.replace("1.0.10+261027", "1.0.9+261026") for name in ASSETS]
    fake = Fake({(REPO, "v1.0.9+261026"): older, (REPO, "v1.0.10+261027"): ASSETS})
    reads = 0

    def promoting(command: list[str]) -> str:  # the second release is published between the plan and the uploads
        nonlocal reads
        said = fake(command)
        if command[:3] == ["gh", "release", "view"]:
            reads += 1
            if reads == 2:
                fake.published.add((REPO, "v1.0.10+261027"))
        return said

    monkeypatch.setattr(upload, "run", promoting)
    first = fake_apk(tmp_path / "old.apk", version="1.0.9+261026")
    second = fake_apk(tmp_path / "new.apk")
    assert main(["--android-home", str(sdk(tmp_path)), str(first), str(second)]) == 1
    assert "release v1.0.10+261027" in capsys.readouterr().err
    assert fake.changes() == []


def test_main_names_a_missing_aapt2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--android-home", str(tmp_path), str(tmp_path / "a.apk")]) == 1
    assert f"tpp-upload: no {aapt2_name()} in {tmp_path / 'build-tools'}" in capsys.readouterr().err


def test_main_reports_a_failed_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)

    def failing(command: list[str]) -> str:
        if command[:3] == ["gh", "release", "upload"]:
            raise UploadError("gh release upload failed: HTTP 403")
        return fake(command)

    monkeypatch.setattr(upload, "run", failing)
    apk = fake_apk(tmp_path / "a.apk")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "tpp-upload: gh release upload failed: HTTP 403" in capsys.readouterr().err


def test_main_reports_a_missing_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = installed(monkeypatch)

    def no_gh(command: list[str]) -> str:
        if command[0] == "gh":
            raise FileNotFoundError("gh is not on PATH")
        return fake(command)

    monkeypatch.setattr(upload, "run", no_gh)
    apk = fake_apk(tmp_path / "a.apk")
    assert main(["--android-home", str(sdk(tmp_path)), str(apk)]) == 1
    assert "tpp-upload: gh is not on PATH" in capsys.readouterr().err


def test_run_needs_the_program_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="gh is not on PATH"):
        run(["gh", "release", "view"])


def test_run_returns_stdout_and_explains_a_failure() -> None:
    assert run([sys.executable, "-c", "print('hi')"]).strip() == "hi"
    with pytest.raises(UploadError, match="boom"):
        run([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"])


def test_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANDROID_HOME", "/android")
    args = arguments(["--dry-run", "--repo", REPO, "a.apk", "folder"])
    assert args.paths == [Path("a.apk"), Path("folder")]
    assert args.android_home == Path("/android")
    assert args.repo == REPO
    assert args.dry_run
    assert not arguments(["a.apk"]).dry_run
    assert arguments(["a.apk"]).repo is None
    assert arguments(["--allow-full-release", "a.apk"]).allow_full_release
    assert not arguments(["a.apk"]).allow_full_release


def test_arguments_refuse_a_repo_that_is_not_owner_slash_name() -> None:
    with pytest.raises(SystemExit):
        arguments(["--repo", "matrix", "a.apk"])
    with pytest.raises(SystemExit):
        arguments(["--repo", "a/b/c", "a.apk"])
    with pytest.raises(SystemExit):
        arguments(["--repo", REPO])
