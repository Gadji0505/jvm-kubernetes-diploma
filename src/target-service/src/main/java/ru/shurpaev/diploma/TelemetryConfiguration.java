package ru.shurpaev.diploma;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.registry.otlp.OtlpConfig;
import io.micrometer.registry.otlp.OtlpHttpMetricsSender;
import io.micrometer.registry.otlp.OtlpMetricsSender;
import io.micrometer.core.ipc.http.HttpUrlConnectionSender;
import org.springframework.boot.actuate.autoconfigure.metrics.MeterRegistryCustomizer;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import java.time.Duration;
import java.net.Proxy;

@Configuration(proxyBeanMethods = false)
public class TelemetryConfiguration {
    @Bean
    MeterRegistryCustomizer<MeterRegistry> processIdentity(JvmIdentity identity) {
        return registry -> registry.config().commonTags("jvm_run_id", identity.value());
    }

    @Bean
    @ConditionalOnProperty(name = "management.otlp.metrics.export.enabled", havingValue = "true")
    OtlpConfig processOtlpConfig(JvmIdentity identity,
            @Value("${workload.otlp.url}") String endpoint,
            @Value("${workload.otlp.step}") Duration step,
            @Value("${POD_UID:}") String podUid, @Value("${POD_NAME:}") String podName,
            @Value("${POD_NAMESPACE:}") String namespace) {
        return new ProcessOtlpConfig(endpoint, step, identity, podUid, podName, namespace);
    }

    @Bean
    @ConditionalOnProperty(name = "management.otlp.metrics.export.enabled", havingValue = "true")
    OtlpMetricsSender boundedOtlpSender() {
        return new OtlpHttpMetricsSender(new HttpUrlConnectionSender(
                Duration.ofSeconds(1), Duration.ofSeconds(2), Proxy.NO_PROXY));
    }
}
