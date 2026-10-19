package ru.shurpaev.diploma;

import io.micrometer.registry.otlp.OtlpConfig;

import java.net.URI;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/** Bounded, reproducible metrics transport with the application's authoritative JVM identity. */
public final class ProcessOtlpConfig implements OtlpConfig {
    private final Map<String, String> values;
    private final Map<String, String> attributes;

    public ProcessOtlpConfig(String endpoint, Duration step, JvmIdentity identity,
                             String podUid, String podName, String namespace) {
        URI uri = URI.create(endpoint);
        if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || uri.getPort() == 0 || uri.getPort() > 65535
                || !"/v1/metrics".equals(uri.getPath())) {
            throw new IllegalArgumentException("OTLP requires an explicit credential-free HTTP(S) /v1/metrics endpoint");
        }
        if (step.compareTo(Duration.ofSeconds(1)) < 0 || step.compareTo(Duration.ofMinutes(1)) > 0) {
            throw new IllegalArgumentException("OTLP metrics step must be between 1 and 60 seconds");
        }
        values = Map.of("otlp.url", endpoint, "otlp.step", step.toString(),
                "otlp.batchSize", "1000",
                "otlp.aggregationTemporality", "CUMULATIVE", "otlp.baseTimeUnit", "SECONDS");
        var resource = new LinkedHashMap<String, String>();
        resource.put("service.name", "jvm-target-service");
        resource.put("service.instance.id", identity.value());
        add(resource, "k8s.pod.uid", podUid);
        add(resource, "k8s.pod.name", podName);
        add(resource, "k8s.namespace.name", namespace);
        attributes = Map.copyOf(resource);
    }

    private static void add(Map<String, String> attributes, String name, String value) {
        if (!value.isEmpty()) {
            if (!value.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,252}")) {
                throw new IllegalArgumentException("Invalid downward API identity: " + name);
            }
            attributes.put(name, value);
        }
    }

    @Override
    public String get(String key) {
        return values.get(key);
    }

    @Override
    public Map<String, String> resourceAttributes() {
        return attributes;
    }
}
