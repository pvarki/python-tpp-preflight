from pathlib import Path

from tpp_preflight.tpp import KIT_LIMIT, pitfalls, read_log, with_tpp_settings

SECRET = "s3cr3t-run-only"  # pragma: allowlist secret


def test_settings_keep_the_plugins_and_add_tpps() -> None:
    before = "atakVersion=5.6.0\norg.gradle.jvmargs=-Xmx4g -Dfile.encoding=UTF-8\n"
    after = with_tpp_settings(before, "https://127.0.0.1:1/", SECRET, Path("/w/trust.jks")).splitlines()
    assert after[0] == "atakVersion=5.6.0"
    assert "org.gradle.jvmargs=-Xmx4g -Dfile.encoding=UTF-8 -Djavax.net.ssl.trustStore=/w/trust.jks" in after[1]
    assert f"takrepo.password={SECRET}" in after
    assert {"takrepo.force=true", "takrepo.snapshot=false", "takdev.production=true"} <= set(after)
    assert sum(line.startswith("org.gradle.jvmargs=") for line in after) == 1


def test_settings_add_jvmargs_when_the_plugin_has_none() -> None:
    after = with_tpp_settings("atakVersion=5.8.0\n", "https://h/", SECRET, Path("/t.jks"))
    assert "org.gradle.jvmargs=-Djavax.net.ssl.trustStore=/t.jks" in after


def test_success() -> None:
    verdict = read_log("ATAK SDK api: com.atakmap.app.civ.common:api:5.6.0.19\nBUILD SUCCESSFUL in 5m\n", SECRET, True)
    assert verdict.passed
    assert verdict.sdk == ["ATAK SDK api: com.atakmap.app.civ.common:api:5.6.0.19"]


def test_kit_limit_passes_only_with_the_apk() -> None:
    log = f"* What went wrong:\nExecution failed for task ':app:assembleCivRelease'.\n> {KIT_LIMIT} (index = 0)\n"
    assert read_log(log, SECRET, True).passed
    assert not read_log(log, SECRET, False).passed
    assert read_log(log, SECRET, True).error.startswith("Execution failed")


def test_verification_failures_fail() -> None:
    log = (
        "> Dependency verification failed for configuration ':app:civReleaseCoreRules'\n"
        "  2 artifacts failed verification:\n"
        "    - coreRules-5.6.0.26.pom (com.atakmap.app.civ.release:coreRules:5.6.0.26) from repository takrepo\n"
        "    - coreRules-5.6.0.26.txt (com.atakmap.app.civ.release:coreRules:5.6.0.26) from repository takrepo\n"
        "  If the artifacts are trustworthy\n"
    )
    verdict = read_log(log, SECRET, True)
    assert not verdict.passed
    assert len(verdict.verification) == 2


def test_single_verification_failure_is_named() -> None:
    log = "  One artifact failed verification: a-1.pom (g:a:1) from repository x\nBUILD SUCCESSFUL\n"
    verdict = read_log(log, SECRET, True)
    assert verdict.verification == ["a-1.pom (g:a:1)"]
    assert not verdict.passed


def test_disabled_sdk_download_is_a_pitfall() -> None:
    assert pitfalls("a=1\nandroid.builder.sdkDownload=false\n")
    assert not pitfalls("a=1\nandroid.builder.sdkDownload=true\n")
    verdict = read_log("BUILD SUCCESSFUL\n", SECRET, True)
    verdict.pitfalls = pitfalls("android.builder.sdkDownload = false")
    assert not verdict.passed


def test_leaked_password_and_mutate_error_fail() -> None:
    assert not read_log(f"password {SECRET}\nBUILD SUCCESSFUL\n", SECRET, True).passed
    log = "> Cannot mutate content repository descriptor 'takArtifactoryVirtual' after repository has been used\n"
    assert read_log(log, SECRET, True).mutate_error
