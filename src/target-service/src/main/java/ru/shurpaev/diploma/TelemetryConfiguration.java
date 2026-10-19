package ru.shurpaev.diploma;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.boot.actuate.autoconfigure.metrics.MeterRegistryCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
public class TelemetryConfiguration {
    @Bean
    MeterRegistryCustomizer<MeterRegistry> processIdentity(JvmIdentity identity) {
        return registry -> registry.config().commonTags("jvm_run_id", identity.value());
    }
}
