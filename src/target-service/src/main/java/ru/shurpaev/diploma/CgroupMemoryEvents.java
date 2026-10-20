package ru.shurpaev.diploma;

import io.micrometer.core.instrument.FunctionCounter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.binder.MeterBinder;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;

/** Fresh kernel counters, not an inference from whether the main JVM restarted. */
@Component
public final class CgroupMemoryEvents implements MeterBinder {
    private final Path membershipFile;
    private final Path mountInfoFile;

    public CgroupMemoryEvents() {
        this(Path.of("/proc/self/cgroup"), Path.of("/proc/self/mountinfo"));
    }

    CgroupMemoryEvents(Path membershipFile, Path mountInfoFile) {
        this.membershipFile = membershipFile;
        this.mountInfoFile = mountInfoFile;
    }

    public MemoryEvents snapshot() {
        try {
            String membership = null;
            for (String line : read(membershipFile, 16384).lines().toList()) {
                String[] fields = line.split(":", 3);
                if (fields.length == 3 && fields[0].equals("0") && fields[1].isEmpty()) {
                    if (membership != null) throw new IllegalArgumentException("Ambiguous unified membership");
                    membership = fields[2];
                }
            }
            if (membership == null) throw new IllegalArgumentException("Unified cgroup is unavailable");
            String group = canonicalGroup(membership);
            var candidates = new ArrayList<Path>();
            for (String line : read(mountInfoFile, 1048576).lines().toList()) {
                String[] sides = line.split(" - ", 2);
                if (sides.length != 2 || !sides[1].startsWith("cgroup2 ")) continue;
                String[] fields = sides[0].split(" +");
                if (fields.length < 6) throw new IllegalArgumentException("Invalid cgroup mountinfo");
                String root = canonicalGroup(unescape(fields[3]));
                Path mount = absolute(unescape(fields[4]));
                if (!group.equals(root) && !root.equals("/") && !group.startsWith(root + "/")) continue;
                String relative = group.equals(root) ? "" : group.substring(root.equals("/") ? 1 : root.length() + 1);
                Path file = mount.resolve(relative).resolve("memory.events.local").normalize();
                if (!file.startsWith(mount)) throw new IllegalArgumentException("Cgroup path escaped mount");
                if (Files.exists(file)) candidates.add(file);
            }
            if (candidates.isEmpty()) throw new IllegalArgumentException("No readable local memory events mount");
            Path events = candidates.getFirst();
            for (Path candidate : candidates) {
                if (!Files.isSameFile(events, candidate)) throw new IllegalArgumentException("Ambiguous memory controller");
            }
            Map<String, Long> values = new HashMap<>();
            for (String line : read(events, 16384).lines().toList()) {
                String[] fields = line.strip().split("\\s+");
                if (fields.length != 2 || !fields[0].matches("[a-z_]+") || !fields[1].matches("[0-9]+")) {
                    throw new IllegalArgumentException("Malformed memory events counter");
                }
                long value = Long.parseLong(fields[1]);
                if (values.putIfAbsent(fields[0], value) != null) throw new IllegalArgumentException("Duplicate memory event");
            }
            for (String required : new String[]{"oom", "oom_kill", "max"}) {
                if (!values.containsKey(required)) throw new IllegalArgumentException("Missing memory event");
            }
            return new MemoryEvents(true, null, membership, events.toString(), "cgroup_v2_local",
                    values.get("oom"), values.get("oom_kill"), values.get("max"), System.currentTimeMillis());
        } catch (IOException | IllegalArgumentException | SecurityException exception) {
            // A Windows host, unavailable controller or malformed file is not zero events.
            return new MemoryEvents(false, "unreadable_or_invalid_cgroup_v2_memory_events", null, null,
                    "cgroup_v2_local", null, null, null, System.currentTimeMillis());
        }
    }

    private static String read(Path path, int limit) throws IOException {
        try (var stream = Files.newInputStream(path)) {
            byte[] bytes = stream.readNBytes(limit + 1);
            if (bytes.length > limit) throw new IllegalArgumentException("Kernel metadata exceeds byte budget");
            return new String(bytes, StandardCharsets.UTF_8);
        }
    }

    private static Path absolute(String value) {
        Path path = Path.of(value);
        if (!path.isAbsolute() || !path.normalize().equals(path)) throw new IllegalArgumentException("Noncanonical cgroup path");
        return path;
    }

    private static String canonicalGroup(String value) {
        if (!value.startsWith("/") || (value.length() > 1 && value.endsWith("/")) || value.contains("//")) {
            throw new IllegalArgumentException("Noncanonical unified membership path");
        }
        for (String part : value.split("/")) {
            if (part.equals(".") || part.equals("..")) throw new IllegalArgumentException("Cgroup traversal");
        }
        return value;
    }

    private static String unescape(String value) {
        return value.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\");
    }

    @Override
    public void bindTo(MeterRegistry registry) {
        Gauge.builder("workload.cgroup.memory.events.available", this, source -> source.snapshot().available() ? 1 : 0)
                .description("Whether fresh cgroup v2 local memory event counters can be read").register(registry);
        FunctionCounter.builder("workload.cgroup.memory.oom.kills", this, source -> {
            MemoryEvents events = source.snapshot();
            return events.available() ? events.oomKills().doubleValue() : Double.NaN;
        }).description("Processes in this local cgroup killed by any OOM killer").register(registry);
        FunctionCounter.builder("workload.cgroup.memory.oom.events", this, source -> {
            MemoryEvents events = source.snapshot();
            return events.available() ? events.oomEvents().doubleValue() : Double.NaN;
        }).description("Local cgroup memory oom events; not a count of killed processes").register(registry);
    }

    public record MemoryEvents(boolean available, String unavailableReason, String cgroupPath, String eventsFile,
                               String scope, Long oomEvents, Long oomKills, Long maxEvents, long observedAtEpochMillis) { }
}
