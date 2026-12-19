import hashlib
import io
import struct
import zipfile
from pathlib import Path

import pytest

from tpp_preflight.result import (
    APK,
    TPP_CERTIFICATE,
    ResultError,
    certificates,
    cves,
    failure,
    findings,
    main,
    read,
)

PASSED_LOG = (
    "ATAK SDK 5.8.0.x: devkit mode\n"
    "devkitVersion option => 5.8.0\n"
    "sdkPath option => /app/plugin-src/OpenDefenceExample/sdk\n"
    "ATAK SDK api: com.atakmap.app.civ.common:api:5.8.0.9\n"
    "BUILD SUCCESSFUL in 3m 10s\n"
)
FAILED_LOG = (
    "devkitVersion option => 5.6.0\n"
    "FAILURE: Build failed with an exception.\n\n"
    "* What went wrong:\n"
    "Execution failed for task ':app:compileReleaseAidl'.\n"
    "> Dependency verification failed for configuration ':app:releaseCompileClasspath'\n\n"
    "* Try:\n> Run with --stacktrace\n\n"
    "BUILD FAILED in 2m 51s\n"
)
FVDL_NS = "xmlns://www.fortifysoftware.com/schema/fvdl"


def vulnerability(subtype: str, path: str, line: int) -> str:
    return (
        "<Vulnerability><ClassInfo><Type>Password Management</Type>"
        f"<Subtype>{subtype}</Subtype></ClassInfo>"
        "<InstanceInfo><InstanceSeverity>4.0</InstanceSeverity></InstanceInfo>"
        "<AnalysisInfo><Unified><Trace><Primary><Entry><Node>"
        f'<SourceLocation path="{path}" line="{line}"/>'
        "</Node></Entry></Primary></Trace></Unified></AnalysisInfo></Vulnerability>"
    )


def fpr(*vulnerabilities: str) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "audit.fvdl",
            f'<FVDL xmlns="{FVDL_NS}"><Vulnerabilities>{"".join(vulnerabilities)}</Vulnerabilities></FVDL>',
        )
    return data.getvalue()


def button(name: str, kind: str, identifier: str) -> str:
    return (
        f'<button class="copybutton" title="x" data-display-name="{name}" data-sha1="00" data-pkgurl="" '
        f'data-type-to-suppress="{kind}" data-id-to-suppress="{identifier}">suppress</button>'
    )


REPORT = (
    "<html>"
    + button("takdevlint.aar", "cve", "CVE-2025-54057")
    + button("takdevlint.aar", "cpe", "cpe:/a:apache:zookeeper")
    + "</html>"
)


def lv(data: bytes) -> bytes:
    return struct.pack("<I", len(data)) + data


def signed_apk(*certs: bytes, scheme: int = 0xF05368C0) -> bytes:
    """A zip with an APK Signing Block whose signers carry these certificates; nothing in it is really signed."""
    signers = b""
    for cert in certs:
        signed_data = lv(b"") + lv(lv(cert)) + struct.pack("<II", 24, 0x7FFFFFFF) + lv(b"")
        signers += lv(lv(signed_data) + struct.pack("<II", 24, 0x7FFFFFFF) + lv(b"") + lv(b"key"))
    pairs = b""
    for identifier, value in ((0x42726577, b"\0" * 8), (scheme, lv(signers))):
        pairs += struct.pack("<QI", len(value) + 4, identifier) + value
    size = len(pairs) + 8 + 16
    block = struct.pack("<Q", size) + pairs + struct.pack("<Q", size) + b"APK Sig Block 42"
    entries = io.BytesIO()
    with zipfile.ZipFile(entries, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"manifest")
    data = entries.getvalue()
    directory = data.rfind(b"PK\x01\x02")
    end = data.rfind(b"PK\x05\x06")
    eocd = bytearray(data[end:])
    struct.pack_into("<I", eocd, 16, directory + len(block))
    return data[:directory] + block + data[directory:end] + bytes(eocd)


def result_zip(path: Path, files: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def test_failure_reads_what_went_wrong() -> None:
    assert failure(FAILED_LOG) == [
        "Execution failed for task ':app:compileReleaseAidl'.",
        "> Dependency verification failed for configuration ':app:releaseCompileClasspath'",
    ]
    assert failure(PASSED_LOG) == []


def test_findings() -> None:
    found = findings(
        fpr(
            vulnerability("Password in Comment", "app/Settings.kt", 113),
            vulnerability("Hardcoded Password", "app/Settings.kt", 113),
            "<Vulnerability><ClassInfo><Type>Other</Type></ClassInfo></Vulnerability>",
        )
    )
    assert found == [
        "?: Other (severity ?)",
        "app/Settings.kt:113: Password Management / Hardcoded Password (severity 4.0)",
        "app/Settings.kt:113: Password Management / Password in Comment (severity 4.0)",
    ]
    assert findings(fpr()) == []


def test_findings_refuse_a_dtd() -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("audit.fvdl", '<!DOCTYPE x [<!ENTITY a "b">]><FVDL/>')
    with pytest.raises(ResultError, match="DTD"):
        findings(data.getvalue())


def test_cves_leave_out_cpes() -> None:
    assert cves(REPORT) == [("takdevlint.aar", "CVE-2025-54057")]
    assert cves("<html></html>") == []


def test_certificates() -> None:
    tpp = b"tpp-cert"
    assert certificates(signed_apk(tpp)) == [hashlib.sha256(tpp).hexdigest()]
    assert certificates(signed_apk(b"a", b"b", scheme=0x7109871A)) == [
        hashlib.sha256(b"a").hexdigest(),
        hashlib.sha256(b"b").hexdigest(),
    ]
    assert certificates(signed_apk(b"x", scheme=0x12345678)) == []
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as archive:
        archive.writestr("a", b"a")
    assert certificates(plain.getvalue()) == []
    with pytest.raises(ResultError, match="not a zip"):
        certificates(b"not an apk")


def test_read_a_passed_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    apk = signed_apk(b"tpp-cert")
    monkeypatch.setattr("tpp_preflight.result.TPP_CERTIFICATE", hashlib.sha256(b"tpp-cert").hexdigest())
    path = result_zip(
        tmp_path / "r.zip",
        {"build.log": PASSED_LOG, APK: apk, "scan_results.fpr": fpr(), "dependency-check-report.html": REPORT},
    )
    result = read(path)
    assert (result.root, result.line, result.sdk, result.passed) == ("OpenDefenceExample", "5.8", "5.8.0.9", True)
    assert result.apk_sha256 == hashlib.sha256(apk).hexdigest()


def test_main_passes_a_clean_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("tpp_preflight.result.TPP_CERTIFICATE", hashlib.sha256(b"tpp-cert").hexdigest())
    path = result_zip(
        tmp_path / "r.zip",
        {
            "build.log": PASSED_LOG,
            APK: signed_apk(b"tpp-cert"),
            "scan_results.fpr": fpr(),
            "dependency-check-report.html": REPORT,
        },
    )
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "OpenDefenceExample, ATAK 5.8 (SDK 5.8.0.9): PASS" in out
    assert "signer: TPP's certificate" in out
    assert "fortify: 0 findings" in out
    assert "CVE-2025-54057 in takdevlint.aar (known false positive)" in out


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"build.log": FAILED_LOG}, "-> a POM may need a trust line: run tpp-check"),
        ({"build.log": "nothing\n"}, "no BUILD SUCCESSFUL and no reason"),
        ({"build.log": PASSED_LOG}, ": FAIL"),
        ({"build.log": PASSED_LOG, APK: signed_apk(b"other")}, "not TPP's certificate alone"),
        (
            {"build.log": PASSED_LOG, "scan_results.fpr": fpr(vulnerability("Hardcoded Password", "a.kt", 1))},
            "a.kt:1: Password Management / Hardcoded Password",
        ),
        (
            {"build.log": PASSED_LOG, "dependency-check-report.html": button("x.jar", "cve", "CVE-2026-1")},
            "dependency-check: CVE-2026-1 in x.jar\n",
        ),
    ],
)
def test_main_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], files: dict[str, bytes | str], expected: str
) -> None:
    assert main([str(result_zip(tmp_path / "r.zip", files))]) == 1
    assert expected in capsys.readouterr().out


def test_main_names_what_is_not_a_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "x.zip").write_bytes(b"not a zip")
    other = result_zip(tmp_path / "other.zip", {"a.txt": "a"})
    assert main([str(tmp_path / "x.zip"), str(other)]) == 1
    err = capsys.readouterr().err
    assert "x.zip: not a zip file" in err
    assert "other.zip: no build.log" in err


def test_the_tpp_certificate_is_pinned() -> None:
    pinned = "f24a38057275fcecf67be975ab803d12f75dc23581bef69cba9eb03a15bb8c17"  # pragma: allowlist secret
    assert pinned == TPP_CERTIFICATE
