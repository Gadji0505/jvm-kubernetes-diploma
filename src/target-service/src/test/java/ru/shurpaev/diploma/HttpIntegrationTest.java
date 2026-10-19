package ru.shurpaev.diploma;

import com.fasterxml.jackson.databind.JsonNode;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.autoconfigure.actuate.observability.AutoConfigureObservability;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpStatus;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureObservability
class HttpIntegrationTest {
    @Autowired
    private TestRestTemplate http;

    @Test
    void genuineHttpWorkloadAndReadinessRespond() {
        var response = http.getForEntity("/work?profile=MIXED&allocationKib=3&blockKib=2&cpuIterations=100", JsonNode.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody()).isNotNull();
        assertThat(response.getBody().get("allocatedBytes").asLong()).isEqualTo(3072);
        assertThat(http.getForEntity("/actuator/health/readiness", JsonNode.class).getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(http.getForEntity("/actuator/health/liveness", JsonNode.class).getStatusCode()).isEqualTo(HttpStatus.OK);
    }

    @Test
    void invalidParametersReturn400Not500() {
        for (String query : new String[] {"allocationKib=-1", "blockKib=0", "cpuIterations=999999999",
                "profile=UNKNOWN", "retainKib=1", "allocationKib=not-a-number"}) {
            assertThat(http.getForEntity("/work?" + query, String.class).getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        }
    }

    @Test
    void prometheusExportsJvmAndRealWorkloadCounters() {
        http.getForEntity("/work?profile=ALLOCATION&allocationKib=32", JsonNode.class);
        var response = http.getForEntity("/actuator/prometheus", String.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody()).contains("jvm_memory_used_bytes", "workload_requests_completed_total",
                "workload_allocated_bytes_total", "workload_duration_seconds_bucket", "jvm_run_id=\"local-");
    }

    @Test
    void actualJvmConfigurationIsObservable() {
        var response = http.getForEntity("/configuration", JsonNode.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody()).isNotNull();
        assertThat(response.getBody().get("maximumHeapBytes").asLong()).isPositive();
        assertThat(response.getBody().get("collectors").isArray()).isTrue();
        assertThat(response.getBody().get("jvmRunId").asText()).startsWith("local-");
        assertThat(response.getBody().has("trialId")).isFalse();
    }

    @Test
    void processIdentityIsStableAndGcHistogramContainsRealEvents() {
        var initial = http.getForEntity("/configuration", JsonNode.class).getBody();
        assertThat(initial).isNotNull();
        for (int i = 0; i < 16; i++) {
            assertThat(http.getForEntity("/work?profile=ALLOCATION&allocationKib=8192", String.class).getStatusCode())
                    .isEqualTo(HttpStatus.OK);
        }
        var after = http.getForEntity("/configuration", JsonNode.class).getBody();
        assertThat(after).isNotNull();
        assertThat(after.get("jvmRunId")).isEqualTo(initial.get("jvmRunId"));
        String metrics = http.getForEntity("/actuator/prometheus", String.class).getBody();
        assertThat(metrics).contains("jvm_gc_pause_seconds_bucket", "jvm_gc_pause_seconds_count",
                "jvm_run_id=\"" + initial.get("jvmRunId").asText() + "\"");
    }

    @Test
    void retainedWorkloadCanBeReleased() {
        http.delete("/retained");
        var response = http.getForEntity("/work?profile=RETENTION&allocationKib=4&retainKib=2&cpuIterations=0", JsonNode.class);
        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody()).isNotNull();
        assertThat(response.getBody().get("retainedBytes").asLong()).isEqualTo(2048);
        http.delete("/retained");
    }
}
