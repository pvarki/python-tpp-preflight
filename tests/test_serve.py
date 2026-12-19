import shutil
import ssl
import subprocess
import urllib.request
from pathlib import Path

import pytest

from tpp_preflight.bake import tool
from tpp_preflight.serve import Certificates, certificates, serve


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_serve_answers_over_https_with_its_certificate(tmp_path: Path) -> None:
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(  # noqa: S603
        [
            tool("openssl"),
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    root = tmp_path / "repo"
    (root / "g").mkdir(parents=True)
    (root / "g/a.pom").write_text("<project/>", encoding="utf-8")
    log = tmp_path / "server.log"
    server, url = serve(root, Certificates(cert, key, tmp_path / "unused.jks"), log)
    try:
        context = ssl.create_default_context(cafile=str(cert))
        with urllib.request.urlopen(url + "g/a.pom", context=context, timeout=10) as response:  # noqa: S310
            assert response.read() == b"<project/>"
    finally:
        server.shutdown()
    assert "GET /g/a.pom" in log.read_text(encoding="utf-8")


def test_certificates_are_made_once(tmp_path: Path) -> None:
    folder = tmp_path / "certs"
    folder.mkdir()
    (folder / "trust.jks").write_bytes(b"made earlier")
    made = certificates(folder, tmp_path / "no-jdk-needed")
    assert made.truststore.read_bytes() == b"made earlier"
