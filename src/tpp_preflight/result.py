"""tpp-result: what a TPP result zip says, read without unpacking it by hand.

TPP returns one zip per submission: the build log, the Fortify scan, the dependency-check report and, when the build
passed, the APK it signed. For each zip this prints the plugin and ATAK line it built, whether
the build passed and why not, the APK's sha256 and signing certificate, each Fortify finding with its file and line, and
each dependency-check CVE. It reads only; tpp-upload attaches the APKs to their release.
"""

import argparse
import hashlib
import html
import io
import re
import struct
import sys

# Parsed only after findings() refuses any DTD, which every XML entity attack needs.
import xml.etree.ElementTree as ET  # nosec B405
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

#: The certificate TPP signs plugins with, "TAK Product Center ATAK Untrusted Plugin Release".
TPP_CERTIFICATE = "f24a38057275fcecf67be975ab803d12f75dc23581bef69cba9eb03a15bb8c17"  # pragma: allowlist secret
APK = "app-civ-release-unsigned.apk"
#: dependency-check findings known to be false, by file and CVE. takdevlint is takdev's lint check, not in the APK.
KNOWN_FALSE = {("takdevlint.aar", "CVE-2025-54057")}
#: What a failed build's reason points to, and what to do about it.
ADVICE = (
    ("Dependency verification failed", "a POM may need a trust line: run tpp-check on the checkout"),
    ("Failed to install the following SDK components", "TPP's Android SDK failed to install a component: resubmit"),
    ("Archive is not a ZIP archive", "a download on TPP's side was corrupt: resubmit"),
)
_ROOT = re.compile(r"/app/plugin-src/([^/\s]+)/")
_LINE = re.compile(r"^devkitVersion option => (\d+\.\d+)\.\d+$", re.MULTILINE)
_SDK = re.compile(r"^ATAK SDK api: com\.atakmap\.app\.civ\.common:api:(\S+)$", re.MULTILINE)
_OUTCOME = re.compile(r"^BUILD (SUCCESSFUL|FAILED)\b", re.MULTILINE)
_BUTTON = re.compile(r'<button class="copybutton"([^>]*)>')
_ATTRIBUTE = re.compile(r'([\w-]+)="([^"]*)"')
_NS = "{xmlns://www.fortifysoftware.com/schema/fvdl}"
_SIGNATURE_SCHEMES = (0xF05368C0, 0x7109871A)  # APK Signature Scheme v3, then v2


class ResultError(Exception):
    """A zip that is not a TPP result."""


@dataclass
class Result:
    """What one TPP result zip says."""

    root: str = "?"
    line: str = "?"
    sdk: str = "?"
    passed: bool = False
    reason: list[str] = field(default_factory=list)
    apk_sha256: str | None = None
    certificates: list[str] = field(default_factory=list)
    fortify: list[str] = field(default_factory=list)
    cves: list[tuple[str, str]] = field(default_factory=list)


def failure(log: str) -> list[str]:
    """The lines under Gradle's "What went wrong:", up to the first blank line."""
    lines = log.splitlines()
    for number, text in enumerate(lines):
        if text.strip() == "* What went wrong:":
            reason = []
            for following in lines[number + 1 :]:
                if not following.strip():
                    break
                reason.append(following.rstrip())
            return reason
    return []


def findings(fpr: bytes) -> list[str]:
    """`path:line: Type: Subtype (severity)` for each vulnerability in a Fortify .fpr."""
    with zipfile.ZipFile(io.BytesIO(fpr)) as archive:
        fvdl = archive.read("audit.fvdl")
    if b"<!DOCTYPE" in fvdl or b"<!ENTITY" in fvdl:
        raise ResultError("audit.fvdl has a DTD, which no Fortify output needs")
    found = []
    for vulnerability in ET.fromstring(fvdl).iter(f"{_NS}Vulnerability"):  # noqa: S314 # nosec B314
        kind = " / ".join(
            (vulnerability.findtext(f"{_NS}ClassInfo/{_NS}{tag}") or "").strip() for tag in ("Type", "Subtype")
        ).strip(" /")
        severity = vulnerability.findtext(f"{_NS}InstanceInfo/{_NS}InstanceSeverity") or "?"
        location = next(vulnerability.iter(f"{_NS}SourceLocation"), None)
        where = f"{location.get('path')}:{location.get('line')}" if location is not None else "?"
        found.append(f"{where}: {kind} (severity {severity})")
    return sorted(found)


def cves(report: str) -> list[tuple[str, str]]:
    """(file, CVE) for each vulnerability in dependency-check's HTML report; the CPEs it matched are left out."""
    found = set()
    for button in _BUTTON.findall(report):
        attributes = {key: html.unescape(value) for key, value in _ATTRIBUTE.findall(button)}
        if attributes.get("data-type-to-suppress", "cpe") != "cpe" and "data-id-to-suppress" in attributes:
            found.add((attributes.get("data-display-name", "?"), attributes["data-id-to-suppress"]))
    return sorted(found)


def certificates(apk: bytes) -> list[str]:
    """The sha256 of each signer's certificate in the APK Signing Block (v3, or else v2); not a signature check."""
    end = apk.rfind(b"PK\x05\x06")
    if end < 0:
        raise ResultError("the APK is not a zip")
    directory = struct.unpack_from("<I", apk, end + 16)[0]
    if apk[directory - 16 : directory] != b"APK Sig Block 42":
        return []
    size = struct.unpack_from("<Q", apk, directory - 24)[0]
    pairs: dict[int, bytes] = {}
    offset = directory - size  # the block's id-value pairs, after its own leading size
    while offset < directory - 24:
        length, scheme = struct.unpack_from("<QI", apk, offset)
        pairs[scheme] = apk[offset + 12 : offset + 8 + length]
        offset += 8 + length
    block = next((pairs[scheme] for scheme in _SIGNATURE_SCHEMES if scheme in pairs), None)
    if block is None:
        return []
    digests = []
    for signer in _sequence(block[4 : 4 + _u32(block, 0)]):
        signed_data = next(_sequence(signer), b"")
        digests_end = 4 + _u32(signed_data, 0)
        listed = signed_data[digests_end + 4 : digests_end + 4 + _u32(signed_data, digests_end)]
        digests += [hashlib.sha256(certificate).hexdigest() for certificate in _sequence(listed)]
    return digests


def _u32(data: bytes, offset: int) -> int:
    value: int = struct.unpack_from("<I", data, offset)[0]
    return value


def _sequence(data: bytes) -> Iterator[bytes]:
    """The length-prefixed items of an APK Signing Block sequence."""
    offset = 0
    while offset + 4 <= len(data):
        length = _u32(data, offset)
        yield data[offset + 4 : offset + 4 + length]
        offset += 4 + length


def read(path: Path) -> Result:
    """Read one TPP result zip."""
    result = Result()
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as error:
        raise ResultError("not a zip file") from error
    with archive:
        names = set(archive.namelist())
        if "build.log" not in names:
            raise ResultError("no build.log: not a TPP result zip")
        log = archive.read("build.log").decode("utf-8", errors="replace")
        if root := _ROOT.search(log):
            result.root = root.group(1)
        if line := _LINE.search(log):
            result.line = line.group(1)
        if sdk := _SDK.search(log):
            result.sdk = sdk.group(1)
        outcome = _OUTCOME.findall(log)
        result.passed = outcome[-1:] == ["SUCCESSFUL"] and APK in names
        if not result.passed:
            result.reason = failure(log) or ["the build log has no BUILD SUCCESSFUL and no reason"]
        if APK in names:
            apk = archive.read(APK)
            result.apk_sha256 = hashlib.sha256(apk).hexdigest()
            result.certificates = certificates(apk)
        if "scan_results.fpr" in names:
            result.fortify = findings(archive.read("scan_results.fpr"))
        if "dependency-check-report.html" in names:
            result.cves = cves(archive.read("dependency-check-report.html").decode("utf-8", errors="replace"))
    return result


def report(path: Path, result: Result) -> tuple[list[str], bool]:
    """The lines to print for one result, and whether it needs the developer's attention."""
    lines = [f"{path}: {result.root}, ATAK {result.line} (SDK {result.sdk}): {'PASS' if result.passed else 'FAIL'}"]
    attention = not result.passed
    for text in result.reason:
        lines.append(f"  {text}")
    for cause, advice in ADVICE:
        if not result.passed and any(cause in text for text in result.reason):
            lines.append(f"  -> {advice}")
    if result.apk_sha256 is not None:
        lines.append(f"  apk: {APK} sha256 {result.apk_sha256}")
        if result.certificates == [TPP_CERTIFICATE]:
            lines.append("  signer: TPP's certificate")
        else:
            attention = True
            lines.append(f"  signer: {', '.join(result.certificates) or 'none'}, not TPP's certificate alone")
    lines.append(f"  fortify: {len(result.fortify)} findings")
    lines += [f"    {finding}" for finding in result.fortify]
    attention = attention or bool(result.fortify)
    for name, cve in result.cves:
        known = (name, cve) in KNOWN_FALSE
        attention = attention or not known
        lines.append(f"  dependency-check: {cve} in {name}" + (" (known false positive)" if known else ""))
    return lines, attention


def arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tpp-result", description=__doc__)
    parser.add_argument("zip", type=Path, nargs="+", help="a result zip TPP returned")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Print each result; exit non-zero when a build failed, Fortify found anything or a CVE is not known false."""
    args = arguments(argv)
    status = 0
    for path in args.zip:
        try:
            lines, attention = report(path, read(path))
        except (ResultError, OSError, KeyError, ET.ParseError, struct.error) as error:
            print(f"{path}: {error}", file=sys.stderr)
            status = 1
            continue
        print("\n".join(lines))
        status = status or int(attention)
    return status


if __name__ == "__main__":
    sys.exit(main())
