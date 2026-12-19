from pathlib import Path

from tpp_preflight.mirror import build, rewritten
from tpp_preflight.poms import Coordinates

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'
PARENT = f"<project {NS}><packaging>pom</packaging>\n  <repositories><repository/></repositories></project>"
WITH_JAR = f"<project {NS}><pluginRepositories/></project>"
PLAIN = f"<project {NS}><artifactId>x</artifactId></project>"

UPSTREAM = {
    "org/apache/apache/13/apache-13.pom": PARENT.encode(),
    "com/google/p/protos/2.0/protos-2.0.pom": WITH_JAR.encode(),
    "com/google/p/protos/2.0/protos-2.0.jar": b"PK-jar",
    "org/x/lib/1.0/lib-1.0.pom": PLAIN.encode(),
}

METADATA = """
  <component group="org.apache" name="apache" version="13"><artifact name="apache-13.pom"/></component>
  <component group="com.google.p" name="protos" version="2.0"><artifact name="protos-2.0.pom"/></component>
  <component group="org.x" name="lib" version="1.0"><artifact name="lib-1.0.pom"/></component>
  <component group="org.gone" name="gone" version="1"><artifact name="gone-1.pom"/></component>
"""


def fetch(path: str) -> bytes | None:
    return UPSTREAM.get(path)


def test_rewritten_splits_hits_and_missing() -> None:
    hits, missing = rewritten(
        [Coordinates("org.apache", "apache", "13"), Coordinates("org.x", "lib", "1.0"), Coordinates("a", "b", "1")],
        fetch,
    )
    assert list(hits) == [Coordinates("org.apache", "apache", "13")]
    assert missing == [Coordinates("a", "b", "1")]


def test_build_writes_stripped_poms_and_jars(tmp_path: Path) -> None:
    metadata = tmp_path / "verification-metadata.xml"
    metadata.write_text(METADATA, encoding="utf-8")
    out = tmp_path / "mirror"
    hits, missing = build(metadata, out, fetch)
    assert [str(h) for h in hits] == ["org.apache:apache:13", "com.google.p:protos:2.0"]
    assert [str(m) for m in missing] == ["org.gone:gone:1"]
    parent = (out / "org/apache/apache/13/apache-13.pom").read_text(encoding="utf-8")
    assert "repositories" not in parent
    assert (out / "com/google/p/protos/2.0/protos-2.0.jar").read_bytes() == b"PK-jar"
    assert not (out / "org/apache/apache/13/apache-13.jar").exists()
    assert not (out / "org/x").exists()
