// Replica of TPP's init script (/opt/gradle-build-launcher/init.d/00-tak-artifactory.gradle), from what its log
// shows: one virtual repository first everywhere; added to each project's repositories and buildscript repositories
// before the project configures; put back into the buildscript repositories after it has configured. TAK's virtual
// repository serves TAK's artifacts, the Gradle Plugin Portal's copies of plugins, and POMs with their repository
// references removed; here the stand-in TAK repository, the mirror of rewritten POMs, the portal, Google and Central
// follow it in that order.
import java.net.URI

val tak = URI(System.getenv("TPP_PREFLIGHT_TAK_URL") ?: error("TPP_PREFLIGHT_TAK_URL is not set"))
val mirror = java.io.File(System.getenv("TPP_PREFLIGHT_MIRROR") ?: error("TPP_PREFLIGHT_MIRROR is not set")).toURI()
val secret = System.getenv("TPP_PREFLIGHT_PASSWORD") ?: error("TPP_PREFLIGHT_PASSWORD is not set")

fun RepositoryHandler.virtual() {
    maven {
        name = "takArtifactoryVirtual"
        url = tak
        credentials {
            username = "tpp-preflight"
            password = secret
        }
    }
    maven {
        name = "virtualMirror"
        url = mirror
    }
    maven {
        name = "virtualPortal"
        url = URI("https://plugins.gradle.org/m2/")
    }
    maven {
        name = "virtualGoogle"
        url = URI("https://dl.google.com/dl/android/maven2/")
    }
    maven {
        name = "virtualCentral"
        url = URI("https://repo.maven.apache.org/maven2/")
    }
}

settingsEvaluated {
    for (repositories in listOf(pluginManagement.repositories, dependencyResolutionManagement.repositories)) {
        repositories.clear()
        repositories.virtual()
    }
}

beforeProject {
    repositories.virtual()
    buildscript.repositories.virtual()
}

afterProject {
    buildscript.repositories.findByName("takArtifactoryVirtual")?.let {
        buildscript.repositories.remove(it)
        buildscript.repositories.add(it)
    }
}
