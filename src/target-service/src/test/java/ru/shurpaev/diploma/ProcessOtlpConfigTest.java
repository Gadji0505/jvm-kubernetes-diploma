package ru.shurpaev.diploma;

import org.junit.jupiter.api.Test;
import java.time.Duration;
import java.util.concurrent.TimeUnit;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ProcessOtlpConfigTest {
    @Test
    void metricsTransportIsCumulativeBoundedAndUsesProcessIdentity() {
        var identity = new JvmIdentity("pod-uid");
        var config = new ProcessOtlpConfig("http://collector:4318/v1/metrics", Duration.ofSeconds(5),
                identity, "pod-uid", "target-123", "jvm-opt");
        assertThat(config.resourceAttributes()).containsEntry("service.instance.id", identity.value())
                .containsEntry("k8s.pod.uid", "pod-uid");
        assertThat(config.url()).isEqualTo("http://collector:4318/v1/metrics");
        assertThat(config.step()).isEqualTo(Duration.ofSeconds(5));
        assertThat(config.baseTimeUnit()).isEqualTo(TimeUnit.SECONDS);
        assertThat(config.aggregationTemporality().name()).isEqualTo("CUMULATIVE");
    }

    @Test
    void rejectsAmbiguousEndpointsAndInvalidIntervalsOrIdentity() {
        for (String endpoint : new String[]{"file:///v1/metrics", "http://user:secret@collector/v1/metrics",
                "http://collector/v1/traces", "http://collector/v1/metrics?token=secret",
                "http://collector:0/v1/metrics", "http://collector:65536/v1/metrics"}) {
            assertThatThrownBy(() -> new ProcessOtlpConfig(endpoint, Duration.ofSeconds(5),
                    new JvmIdentity("local"), "", "", "")).isInstanceOf(IllegalArgumentException.class);
        }
        for (Duration step : new Duration[]{Duration.ZERO, Duration.ofMillis(999), Duration.ofSeconds(61)}) {
            assertThatThrownBy(() -> new ProcessOtlpConfig("http://collector/v1/metrics", step,
                    new JvmIdentity("local"), "", "", "")).isInstanceOf(IllegalArgumentException.class);
        }
        assertThatThrownBy(() -> new ProcessOtlpConfig("http://collector/v1/metrics", Duration.ofSeconds(5),
                new JvmIdentity("local"), "invalid uid", "", "")).isInstanceOf(IllegalArgumentException.class);
    }
}
