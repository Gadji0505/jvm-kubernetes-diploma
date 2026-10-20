package ru.shurpaev.diploma;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.assertj.core.api.Assertions.assertThat;

class CgroupMemoryEventsTest {
    @TempDir Path directory;

    private CgroupMemoryEvents reader(String group, String mountRoot, Path mount) throws IOException {
        Files.createDirectories(mount);
        Files.writeString(directory.resolve("cgroup"), "0::" + group + "\n");
        Files.writeString(directory.resolve("mountinfo"), mountLine(mountRoot, mount));
        return new CgroupMemoryEvents(directory.resolve("cgroup"), directory.resolve("mountinfo"));
    }

    private String mountLine(String root, Path mount) {
        return "31 20 0:27 " + root + " " + mount.toString().replace('\\', '/').replace(" ", "\\040")
                + " rw,nosuid,nodev,noexec,relatime - cgroup2 cgroup rw\n";
    }

    private void events(Path file, long kills) throws IOException {
        Files.writeString(file, "high 2\nmax 9\noom_kill " + kills + "\noom 7\nlow 0\nfuture_event 1\n");
    }

    @Test void readsFreshExactCountersAndMountpointEscapes() throws IOException {
        Path mount = directory.resolve("space mount");
        var reader = reader("/", "/", mount);
        events(mount.resolve("memory.events.local"), 4);
        var initial = reader.snapshot();
        assertThat(initial.available()).isTrue();
        assertThat(initial.cgroupPath()).isEqualTo("/");
        assertThat(initial.scope()).isEqualTo("cgroup_v2_local");
        assertThat(initial.oomKills()).isEqualTo(4);
        assertThat(initial.oomEvents()).isEqualTo(7);
        assertThat(initial.maxEvents()).isEqualTo(9);
        events(mount.resolve("memory.events.local"), 5);
        assertThat(reader.snapshot().oomKills()).isEqualTo(5);
    }

    @Test void resolvesMembershipRelativeToBindMountRoot() throws IOException {
        Path mount = directory.resolve("mount");
        var reader = reader("/tenant/java", "/tenant", mount);
        Files.createDirectories(mount.resolve("java"));
        events(mount.resolve("java/memory.events.local"), 3);
        assertThat(reader.snapshot().oomKills()).isEqualTo(3);
        assertThat(reader.snapshot().eventsFile()).isEqualTo(mount.resolve("java/memory.events.local").toString());
    }

    @Test void missingMalformedDuplicateAndOverflowCountersAreUnavailable() throws IOException {
        Path mount = directory.resolve("mount");
        var reader = reader("/", "/", mount);
        for (String content : new String[]{"oom 1\nmax 2\n", "oom 1\noom_kill -1\nmax 2\n",
                "oom 1\noom_kill 2\nmax 2\noom_kill 3\n", "oom 1\noom_kill 9223372036854775808\nmax 2\n"}) {
            Files.writeString(mount.resolve("memory.events.local"), content);
            var result = reader.snapshot();
            assertThat(result.available()).isFalse();
            assertThat(result.oomKills()).isNull();
            assertThat(result.unavailableReason()).isNotBlank();
        }
        Files.delete(mount.resolve("memory.events.local"));
        assertThat(reader.snapshot().available()).isFalse();
    }

    @Test void v1AndForeignMembershipDoNotReadRootOrInventZero() throws IOException {
        Path mount = directory.resolve("mount");
        var reader = reader("/other/java", "/tenant", mount);
        events(mount.resolve("memory.events.local"), 0);
        assertThat(reader.snapshot().available()).isFalse();
        Files.writeString(directory.resolve("cgroup"), "3:memory:/other/java\n");
        assertThat(reader.snapshot().available()).isFalse();
    }

    @Test void ambiguousMountsAreRejected() throws IOException {
        Path mount = directory.resolve("mount");
        var reader = reader("/", "/", mount);
        Path other = Files.createDirectory(directory.resolve("other"));
        events(mount.resolve("memory.events.local"), 0);
        events(other.resolve("memory.events.local"), 0);
        Files.writeString(directory.resolve("mountinfo"), mountLine("/", mount) + mountLine("/", other));
        assertThat(reader.snapshot().available()).isFalse();
    }

    @Test void countersAndAvailabilityUseActualFilesAndMissingIsNan() throws IOException {
        Path mount = directory.resolve("mount");
        var reader = reader("/", "/", mount);
        events(mount.resolve("memory.events.local"), 4);
        var registry = new SimpleMeterRegistry();
        try {
            reader.bindTo(registry);
            var counter = registry.get("workload.cgroup.memory.oom.kills").functionCounter();
            assertThat(counter.count()).isEqualTo(4);
            events(mount.resolve("memory.events.local"), 6);
            assertThat(counter.count()).isEqualTo(6);
            Files.delete(mount.resolve("memory.events.local"));
            assertThat(counter.count()).isNaN();
            assertThat(registry.get("workload.cgroup.memory.events.available").gauge().value()).isZero();
        } finally {
            registry.close();
        }
    }
}
