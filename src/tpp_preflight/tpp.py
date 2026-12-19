"""What TPP does to a plugin's build, and how to read the replayed build's log."""

import re
from dataclasses import dataclass, field
from pathlib import Path

#: The user name the replay gives TPP's devkit settings; the password is random per run.
USER = "tpp-preflight"
#: takdev's last step reads TAK's real ATAK APK, which the stand-in cannot provide.
KIT_LIMIT = "index is out of range 0..-1"


def with_tpp_settings(properties: str, url: str, password: str, truststore: Path) -> str:
    """gradle.properties as TPP leaves it: takrepo.* and takdev.production added, the stand-in's CA trusted."""
    lines = properties.splitlines()
    jvmargs = next((line.split("=", 1)[1] for line in lines if line.startswith("org.gradle.jvmargs=")), "")
    trust = f"-Djavax.net.ssl.trustStore={truststore} -Djavax.net.ssl.trustStorePassword=changeit"
    kept = [line for line in lines if not line.startswith("org.gradle.jvmargs=")]
    added = [
        f"org.gradle.jvmargs={f'{jvmargs} {trust}'.strip()}",
        "takrepo.force=true",
        "takrepo.snapshot=false",
        f"takrepo.url={url}",
        f"takrepo.user={USER}",
        f"takrepo.password={password}",
        "takdev.production=true",
    ]
    return "\n".join([*kept, *added]) + "\n"


def pitfalls(properties: str) -> list[str]:
    """What in gradle.properties fails on TPP although a developer machine hides it."""
    found = []
    if re.search(r"^android\.builder\.sdkDownload\s*=\s*false\s*$", properties, re.MULTILINE):
        found.append(
            "android.builder.sdkDownload=false: TPP's image lacks the Android platform the SDK targets, "
            "and the build must install it"
        )
    return found


@dataclass
class Verdict:
    """What a replayed build showed."""

    leaked: bool
    succeeded: bool
    kit_limit: bool
    apk_built: bool
    mutate_error: bool
    verification: list[str] = field(default_factory=list)
    sdk: list[str] = field(default_factory=list)
    pitfalls: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def passed(self) -> bool:
        """TPP should build it: no leak, verification holds, and the APK got as far as the stand-in allows."""
        clean = not (self.leaked or self.mutate_error or self.verification or self.pitfalls)
        return clean and (self.succeeded or (self.kit_limit and self.apk_built))


def read_log(log: str, password: str, apk_built: bool) -> Verdict:
    """The verdict on a replayed build's log."""
    lines = log.splitlines()
    verification: list[str] = []
    for index, line in enumerate(lines):
        if "failed verification" in line:
            verification.extend(item.strip()[2:] for item in lines[index + 1 :] if item.strip().startswith("- "))
            verification.extend(re.findall(r"failed verification: (\S+ \([^)]*\))", line))
    wrong = next((i for i, line in enumerate(lines) if line.startswith("* What went wrong:")), None)
    error = " ".join(line.strip() for line in lines[wrong + 1 : wrong + 3]) if wrong is not None else ""
    return Verdict(
        leaked=password in log,
        succeeded="BUILD SUCCESSFUL" in log,
        kit_limit=KIT_LIMIT in log,
        apk_built=apk_built,
        mutate_error="Cannot mutate content repository descriptor" in log,
        verification=sorted(set(verification)),
        sdk=[line for line in lines if line.startswith("ATAK SDK ")],
        error=error,
    )
