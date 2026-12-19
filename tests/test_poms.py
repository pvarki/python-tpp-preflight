import pytest

from tpp_preflight.poms import Coordinates, declares_repositories, poms_in_metadata, strip_repositories

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def pom(body: str) -> bytes:
    return f"<project {NS}><modelVersion>4.0.0</modelVersion>{body}</project>".encode()


def test_top_level_repositories_are_rewritten() -> None:
    assert declares_repositories(pom("<repositories><repository><id>a</id></repository></repositories>"))


def test_empty_plugin_repositories_are_rewritten_too() -> None:
    assert declares_repositories(pom("<pluginRepositories>\n  </pluginRepositories>"))


def test_active_profile_repositories_are_rewritten() -> None:
    body = (
        "<profiles><profile><id>p</id><activation><activeByDefault>true</activeByDefault></activation>"
        "<repositories><repository><id>a</id></repository></repositories></profile></profiles>"
    )
    assert declares_repositories(pom(body))


def test_inactive_profile_repositories_are_kept() -> None:
    body = "<profiles><profile><id>p</id><repositories><repository/></repositories></profile></profiles>"
    assert not declares_repositories(pom(body))


def test_a_dtd_is_refused() -> None:
    bomb = b'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa">]><project>&a;</project>'
    with pytest.raises(ValueError, match="DTD"):
        declares_repositories(bomb)


def test_plain_pom_is_kept() -> None:
    assert not declares_repositories(pom("<groupId>g</groupId><artifactId>a</artifactId>"))


def test_strip_removes_every_reference_block() -> None:
    text = pom(
        "<a/>\n  <repositories><x/></repositories>\n  <pluginRepositories>\n  </pluginRepositories><b/>"
    ).decode()
    stripped = strip_repositories(text)
    assert "epositories" not in stripped
    assert "<a/>" in stripped and "<b/>" in stripped
    assert not declares_repositories(stripped.encode())


def test_metadata_lists_only_components_with_a_pom() -> None:
    metadata = """
      <component group="org.apache" name="apache" version="13">
         <artifact name="apache-13.pom"><sha256 value="ab"/></artifact>
      </component>
      <component group="org.x" name="lib" version="1.0">
         <artifact name="lib-1.0.jar"><sha256 value="cd"/></artifact>
      </component>"""
    assert list(poms_in_metadata(metadata)) == [Coordinates("org.apache", "apache", "13")]


def test_coordinates_path_and_text() -> None:
    c = Coordinates("org.slf4j", "slf4j-parent", "1.7.30")
    assert c.path("pom") == "org/slf4j/slf4j-parent/1.7.30/slf4j-parent-1.7.30.pom"
    assert str(c) == "org.slf4j:slf4j-parent:1.7.30"
