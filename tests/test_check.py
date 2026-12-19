from pathlib import Path

import pytest

from tpp_preflight.check import Trust, fortify_hints, main, trust_line, trusts, untrusted_poms
from tpp_preflight.poms import Coordinates

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
REWRITTEN = f"<project {NS}><repositories><repository/></repositories></project>".encode()
PLAIN = f"<project {NS}><artifactId>x</artifactId></project>".encode()
UPSTREAM = {
    "org/apache/apache/13/apache-13.pom": REWRITTEN,
    "com/google/p/protos/2.0/protos-2.0.pom": REWRITTEN,
    "org/x/lib/1.0/lib-1.0.pom": PLAIN,
}
APACHE = Coordinates("org.apache", "apache", "13")
PROTOS = Coordinates("com.google.p", "protos", "2.0")
COMPONENTS = """
  <components>
   <component group="org.apache" name="apache" version="13"><artifact name="apache-13.pom"/></component>
   <component group="com.google.p" name="protos" version="2.0"><artifact name="protos-2.0.pom"/></component>
   <component group="org.x" name="lib" version="1.0"><artifact name="lib-1.0.pom"/></component>
   <component group="org.gone" name="gone" version="1"><artifact name="gone-1.pom"/></component>
  </components>
"""


def metadata(*trust: str) -> str:
    entries = "\n".join(trust)
    return f"<verification-metadata><configuration><trusted-artifacts>\n{entries}\n</trusted-artifacts></configuration>{COMPONENTS}</verification-metadata>"


def fetch(path: str) -> bytes | None:
    return UPSTREAM.get(path)


def test_trusts_reads_only_the_trusted_artifacts() -> None:
    assert trusts("<verification-metadata/>") == []
    found = trusts(metadata('<trust group="a" name="b" regex="true"/>', "<trust file=\".*-sources.jar\" regex='x'/>"))
    assert [entry.attributes for entry in found] == [
        {"group": "a", "name": "b", "regex": "true"},
        {"file": ".*-sources.jar"},
    ]


@pytest.mark.parametrize(
    ("attributes", "covered"),
    [
        ({"group": "org.apache", "name": "apache", "version": "13", "file": "apache-13.pom"}, True),
        ({"group": "org.apache", "name": "apache", "version": "12", "file": "apache-12.pom"}, False),
        ({"group": "org.apache"}, True),
        ({"group": "org\\.apache", "regex": "true"}, True),
        ({"file": ".*\\.pom", "regex": "true"}, True),
        ({"file": ".*\\.pom"}, False),
        ({"group": "org.apa", "regex": "true"}, False),
        ({"reason": "no selector"}, False),
    ],
)
def test_trust_covers(attributes: dict[str, str], covered: bool) -> None:
    assert Trust(attributes).covers(APACHE, "apache-13.pom") is covered


def test_trust_line_names_one_file() -> None:
    assert trust_line(APACHE) == (
        '<trust group="org.apache" name="apache" version="13" file="apache-13.pom" '
        'reason="TPP mirror strips its repositories"/>'
    )


def test_untrusted_poms() -> None:
    untrusted, missing = untrusted_poms(metadata(), fetch)
    assert untrusted == [PROTOS, APACHE]
    assert missing == [Coordinates("org.gone", "gone", "1")]
    untrusted, _ = untrusted_poms(metadata(trust_line(APACHE), trust_line(PROTOS)), fetch)
    assert untrusted == []


def checkout(path: Path, *trust: str) -> Path:
    (path / "gradle").mkdir(parents=True)
    (path / "gradle/verification-metadata.xml").write_text(metadata(*trust), encoding="utf-8")
    return path


def test_fortify_hints(tmp_path: Path) -> None:
    source = tmp_path / "app/src/main/java/Prefs.kt"
    source.parent.mkdir(parents=True)
    source.write_text(
        'const val PREF_PASSWORD = "pref_password"\n'  # pragma: allowlist secret
        'private val userPwd: String = "key"\n'
        'val credential = "pref_credential"\n'
        "val password = readPassword()\n"
        "// pragma: allowlist secret\n"
        "/** The secret stays in its own file. */\n"
        "// A Secret never stays in its field.\n",
        encoding="utf-8",
    )
    for hidden in ("build/generated/Gen.kt", ".gradle/x/Gen.java"):
        (tmp_path / hidden).parent.mkdir(parents=True)
        (tmp_path / hidden).write_text('val PASSWORD = "x"\n', encoding="utf-8")
    (tmp_path / "build.gradle.kts").write_text('"0123abcd", // pragma: allowlist secret\n', encoding="utf-8")
    (tmp_path / "lib/Keys.java").parent.mkdir()
    (tmp_path / "lib/Keys.java").write_text('static final String KEY_PASSWORD = "k";\n', encoding="utf-8")
    assert list(fortify_hints(tmp_path)) == [
        "app/src/main/java/Prefs.kt:1: PREF_PASSWORD reads as a hard-coded password; name it for what it holds",
        "app/src/main/java/Prefs.kt:2: userPwd reads as a hard-coded password; name it for what it holds",
        "app/src/main/java/Prefs.kt:5: a comment that says secret reads as a password in a comment",
        "app/src/main/java/Prefs.kt:7: a comment that says secret reads as a password in a comment",
        "lib/Keys.java:1: KEY_PASSWORD reads as a hard-coded password; name it for what it holds",
    ]


def test_main_fails_on_a_missing_trust_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plugin = checkout(tmp_path / "plugin", trust_line(APACHE))
    (plugin / "Keys.kt").write_text('val PASSWORD_KEY = "k"\n', encoding="utf-8")
    assert main([str(plugin)], fetch) == 1
    out = capsys.readouterr().out
    assert f"untrusted: {PROTOS} is rewritten by TPP's mirror" in out
    assert f"  {trust_line(PROTOS)}" in out
    assert "unknown: org.gone:gone:1.pom" in out
    assert "fortify: Keys.kt:1: PASSWORD_KEY" in out
    assert out.endswith("tpp-check: 1 POM trust lines missing\n")


def test_main_passes_with_hints_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plugin = checkout(tmp_path / "plugin", trust_line(APACHE), trust_line(PROTOS))
    (plugin / "Keys.kt").write_text('val PASSWORD_KEY = "k"\n', encoding="utf-8")
    assert main([str(plugin)], fetch) == 0
    assert "fortify: Keys.kt:1" in capsys.readouterr().out


def test_main_needs_the_metadata(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path)], fetch) == 1
    assert "verification-metadata.xml is missing" in capsys.readouterr().err
