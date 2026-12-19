import hashlib
import os
import re
import shutil
import struct
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

from tpp_preflight.manual import (
    ENTRY,
    TEMPLATE,
    ManualError,
    add,
    build,
    imports,
    main,
    properties_of,
    root_of,
    typst_version,
    with_versions,
)

ROOT = "OpenDefenceExample"
PROPERTIES = "atakVersion=5.8.0\npluginVersion=1.2.3+261109\n"
USERMANUAL = (
    '#import "formatting.typ": *\n'
    '#show: userguide.with(plugin-name: "OD Example", plugin-version: "0.0.0", platform: "ATAK", '
    'platform-version: "0.0.0")\n'
    '#tak-slide[\n= Overview\n\nTap *Send* to post to the `FIRES` feed, _once_.\n#image("images/s01-pane.png")\n]\n'
)


def png() -> bytes:
    """A 1x1 white PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00\xff")) + chunk(b"IEND", b"")
    )


def source_zip(path: Path, files: dict[str, bytes | str] | None = None) -> Path:
    contents: dict[str, bytes | str] = {
        "gradle.properties": PROPERTIES,
        "docs/user_manual/usermanual.typ": USERMANUAL,
        "docs/user_manual/images/s01-pane.png": png(),
        "gradlew": "#!/bin/sh\n",
    }
    contents.update(files or {})
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in contents.items():
            info = zipfile.ZipInfo(f"{ROOT}/{name}", date_time=(2026, 11, 9, 12, 0, 0))
            info.external_attr = (0o100755 if name == "gradlew" else 0o100644) << 16
            archive.writestr(info, data)
    return path


def fake_typst(folder: Path, version: str = "0.13.1") -> str:
    """A stand-in for Typst: `--version` prints the version; `compile` copies its argument list into the PDF."""
    script = folder / "typst"
    script.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"if sys.argv[1] == '--version':\n    print('typst {version} (fake)')\n    sys.exit(0)\n"
        "if 'FAIL' in open(sys.argv[-2]).read():\n    print('error: bad', file=sys.stderr)\n    sys.exit(1)\n"
        "if 'NOFONT' in open(sys.argv[-2]).read():\n    print('warning: unknown font family: libre franklin', file=sys.stderr)\n"
        "open(sys.argv[-1], 'w').write('%PDF ' + ' '.join(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script)


def test_root_of_needs_one_root_folder() -> None:
    assert root_of(["a/b", "a/c/d"]) == "a"
    with pytest.raises(ManualError, match="one root folder"):
        root_of(["a/b", "c/d"])
    with pytest.raises(ManualError, match="one root folder"):
        root_of(["a/b", "top.txt"])


def test_properties_of() -> None:
    assert properties_of(PROPERTIES) == ("1.2.3+261109", "5.8.0")
    with pytest.raises(ManualError, match="atakVersion"):
        properties_of("pluginVersion=1\n")


def test_with_versions_fills_the_title_page() -> None:
    text = with_versions(USERMANUAL, "1.2.3+261109", "5.8.0")
    assert 'plugin-version: "1.2.3+261109"' in text
    assert 'platform-version: "5.8.0"' in text
    with pytest.raises(ManualError, match="plugin-version"):
        with_versions("= Overview\n", "1", "5.8.0")


def test_typst_version_must_match_the_template(tmp_path: Path) -> None:
    assert typst_version(fake_typst(tmp_path)) == "0.13.1"
    with pytest.raises(ManualError, match=r"Typst 0\.13\.x"):
        typst_version(fake_typst(tmp_path, "0.14.0"))


def test_imports_finds_packages(tmp_path: Path) -> None:
    (tmp_path / "a.typ").write_text('#import "@preview/polylux:0.4.0": *\n', encoding="utf-8")
    (tmp_path / "b").mkdir()
    (tmp_path / "b/c.typ").write_text('#import "@preview/other:1.0.0"\n', encoding="utf-8")
    assert imports(tmp_path) == {("preview", "polylux", "0.4.0"), ("preview", "other", "1.0.0")}


def test_build_and_add(tmp_path: Path) -> None:
    zip_path = source_zip(tmp_path / "plugin-atak5.8.zip")
    pdf, plugin, atak = build(zip_path, fake_typst(tmp_path))
    assert (plugin, atak) == ("1.2.3+261109", "5.8.0")
    args = pdf.decode()
    assert "--ignore-system-fonts" in args
    assert "--creation-timestamp 1794225600" in args
    assert re.search(r"--font-path \S+/manual ", args)
    digest = add(zip_path, pdf)
    assert digest == hashlib.sha256(zip_path.read_bytes()).hexdigest()
    with zipfile.ZipFile(zip_path) as archive:
        assert archive.read(f"{ROOT}/{ENTRY}") == pdf
        assert archive.getinfo(f"{ROOT}/gradlew").external_attr >> 16 == 0o100755
    with pytest.raises(ManualError, match="already holds"):
        build(zip_path, fake_typst(tmp_path))


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"docs/user_manual/formatting.typ": "x"}, "replace the template's own formatting.typ"),
        ({"docs/user_manual/titlepage.svg": "x"}, "replace the template's own titlepage.svg"),
        ({"docs/user_manual/fonts/Other.ttf": "x"}, "replace the template's own fonts"),
        ({"docs/user_manual/od-logo.svg": "x"}, "replace the template's own od-logo.svg"),
        ({"docs/user_manual/extra.typ": '#import "@preview/polylux:0.4.0": *\n'}, "imports @preview/polylux:0.4.0"),
        ({"docs/user_manual/usermanual.typ": "= FAIL\n" + USERMANUAL}, "Typst failed"),
        ({"docs/user_manual/usermanual.typ": "= NOFONT\n" + USERMANUAL}, r"fonts are missing \(libre franklin\)"),
    ],
)
def test_build_refuses(tmp_path: Path, files: dict[str, bytes | str], message: str) -> None:
    zip_path = source_zip(tmp_path / "plugin.zip", files)
    with pytest.raises(ManualError, match=message):
        build(zip_path, fake_typst(tmp_path))


def test_build_needs_the_manual(tmp_path: Path) -> None:
    zip_path = tmp_path / "plugin.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(f"{ROOT}/gradle.properties", PROPERTIES)
    with pytest.raises(ManualError, match="has no OpenDefenceExample/docs/user_manual/usermanual.typ"):
        build(zip_path, fake_typst(tmp_path))


def test_main_adds_to_each_zip_and_stops_at_a_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    typst = fake_typst(tmp_path)
    zips = [source_zip(tmp_path / f"plugin-atak{line}.zip") for line in ("5.6", "5.8")]
    assert main([*map(str, zips), "--typst", typst]) == 0
    out = capsys.readouterr().out
    assert out.count("added app/src/main/assets/usermanual.pdf") == 2
    assert main([str(zips[0]), "--typst", typst]) == 1
    assert "already holds" in capsys.readouterr().err
    assert main([str(zips[0]), "--typst", fake_typst(tmp_path, "0.14.0")]) == 1
    assert "needs Typst 0.13.x" in capsys.readouterr().err


def test_main_no_longer_takes_an_sdk(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main([str(source_zip(tmp_path / "plugin.zip")), "--sdk", str(tmp_path)])


@pytest.mark.skipif(shutil.which("typst") is None and not os.environ.get("CI"), reason="Typst is not on PATH")
def test_real_typst_builds_a_pdf_with_the_template(tmp_path: Path) -> None:
    zip_path = source_zip(tmp_path / "plugin.zip")
    typst = shutil.which("typst")
    assert typst is not None
    typst_version(typst)
    pdf, _, _ = build(zip_path, typst)
    assert pdf.startswith(b"%PDF")
    # The template's own fonts, Inter for text and JetBrains Mono for the title page and code, and the zip's date.
    for font in (b"Inter-Regular", b"Inter-SemiBold", b"Inter-Italic", b"Inter-ExtraBold", b"JetBrainsMono-Regular"):
        assert font in pdf
    assert b"D:20261109120000Z" in pdf
    again, _, _ = build(zip_path, typst)
    assert again == pdf


def test_template_files_are_pinned() -> None:
    pins = {}
    for line in (TEMPLATE / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        pins[name] = digest
    present = {
        path.relative_to(TEMPLATE).as_posix()
        for path in TEMPLATE.rglob("*")
        if path.is_file() and path.name not in ("SHA256SUMS", "README.md")
    }
    assert present == set(pins)
    for name, digest in pins.items():
        assert hashlib.sha256((TEMPLATE / name).read_bytes()).hexdigest() == digest, name


@pytest.mark.parametrize("name", ["od-logo.svg", "od-title-bg.jpg"])
def test_template_images_carry_no_provenance_metadata(name: str) -> None:
    data = (TEMPLATE / name).read_bytes().lower()
    for marker in (b"c2pa", b"jumb", b"exif"):
        assert marker not in data
