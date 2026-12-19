"""The stand-in TAK repository over HTTPS on 127.0.0.1, with a throwaway certificate the replayed build trusts."""

import functools
import http.server
import shutil
import ssl

# openssl and the JDK's keytool make the throwaway certificate and truststore; fixed argument lists, no shell.
import subprocess  # nosec B404
import threading
from dataclasses import dataclass
from pathlib import Path

from tpp_preflight.bake import tool


@dataclass(frozen=True)
class Certificates:
    """A self-signed certificate for 127.0.0.1, and a truststore: the JDK's CAs plus that certificate."""

    cert: Path
    key: Path
    truststore: Path


def certificates(folder: Path, java_home: Path) -> Certificates:
    """Make (once per work folder) the server certificate and the replayed build's truststore."""
    folder.mkdir(parents=True, exist_ok=True)
    made = Certificates(folder / "cert.pem", folder / "key.pem", folder / "trust.jks")
    if made.truststore.exists():
        return made
    subprocess.run(  # noqa: S603 # nosec B603
        [
            tool("openssl"),
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "7",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(made.key),
            "-out",
            str(made.cert),
        ],
        check=True,
        capture_output=True,
    )
    shutil.copyfile(java_home / "lib/security/cacerts", made.truststore)
    made.truststore.chmod(0o600)
    subprocess.run(  # noqa: S603 # nosec B603
        [
            str(java_home / "bin/keytool"),
            "-importcert",
            "-noprompt",
            "-alias",
            "tpp-preflight",
            "-file",
            str(made.cert),
            "-keystore",
            str(made.truststore),
            "-storepass",
            "changeit",
        ],
        check=True,
        capture_output=True,
    )
    return made


class _Quiet(http.server.SimpleHTTPRequestHandler):
    log: Path

    def log_message(self, format: str, *args: object) -> None:
        with self.log.open("a", encoding="utf-8") as out:
            out.write((format % args) + "\n")


def serve(root: Path, certs: Certificates, log: Path) -> tuple[http.server.HTTPServer, str]:
    """Serve `root` read-only on a free 127.0.0.1 port until the server is shut down; return it and its URL."""
    handler = type("Handler", (_Quiet,), {"log": log})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=str(root)))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certs.cert, certs.key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"https://127.0.0.1:{server.server_address[1]}/"
