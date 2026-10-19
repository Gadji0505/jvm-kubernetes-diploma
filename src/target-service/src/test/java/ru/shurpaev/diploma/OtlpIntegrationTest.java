package ru.shurpaev.diploma;

import com.fasterxml.jackson.databind.JsonNode;
import com.sun.net.httpserver.HttpServer;
import io.micrometer.registry.otlp.OtlpMeterRegistry;
import io.opentelemetry.proto.collector.metrics.v1.ExportMetricsServiceRequest;
import io.opentelemetry.proto.metrics.v1.ResourceMetrics;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.actuate.observability.AutoConfigureObservability;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.InetSocketAddress;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;

/** Real HTTP workload -> real OTLP protobuf exporter -> bounded local protocol receiver. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@AutoConfigureObservability
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class OtlpIntegrationTest {
    private static final ArrayBlockingQueue<ExportMetricsServiceRequest> RECEIVED = new ArrayBlockingQueue<>(32);
    private static final AtomicBoolean UNAVAILABLE = new AtomicBoolean();
    private static final AtomicInteger REJECTIONS = new AtomicInteger();
    private static final HttpServer RECEIVER = receiver();

    @Autowired
    private TestRestTemplate http;
    @Autowired
    private OtlpMeterRegistry otlp;

    private static HttpServer receiver() {
        try {
            var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/v1/metrics", exchange -> {
                try (exchange) {
                    byte[] body = exchange.getRequestBody().readNBytes(1_048_577);
                    if (body.length > 1_048_576 || !"POST".equals(exchange.getRequestMethod())
                            || !"application/x-protobuf".equals(exchange.getRequestHeaders().getFirst("Content-Type"))) {
                        exchange.sendResponseHeaders(400, -1);
                    } else if (UNAVAILABLE.get()) {
                        REJECTIONS.incrementAndGet();
                        exchange.sendResponseHeaders(503, -1);
                    } else {
                        boolean stored = RECEIVED.offer(ExportMetricsServiceRequest.parseFrom(body));
                        exchange.getResponseHeaders().set("Content-Type", "application/x-protobuf");
                        exchange.sendResponseHeaders(stored ? 200 : 429, -1);
                    }
                }
            });
            server.start();
            return server;
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("management.otlp.metrics.export.enabled", () -> "true");
        registry.add("workload.otlp.url", () -> "http://127.0.0.1:" + RECEIVER.getAddress().getPort() + "/v1/metrics");
        registry.add("workload.otlp.step", () -> "1s");
        registry.add("POD_UID", () -> "otlp-test-pod");
        registry.add("POD_NAME", () -> "target-test");
        registry.add("POD_NAMESPACE", () -> "jvm-opt");
    }

    private static double completed(ResourceMetrics resource) {
        return resource.getScopeMetricsList().stream().flatMap(scope -> scope.getMetricsList().stream())
                .filter(metric -> "workload.requests.completed".equals(metric.getName()))
                .flatMap(metric -> metric.getSum().getDataPointsList().stream())
                .mapToDouble(point -> point.hasAsDouble() ? point.getAsDouble() : point.getAsInt()).sum();
    }

    private static ResourceMetrics awaitCompleted(double minimum) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(15);
        while (System.nanoTime() < deadline) {
            var request = RECEIVED.poll(1, TimeUnit.SECONDS);
            if (request != null) {
                for (var resource : request.getResourceMetricsList()) {
                    if (completed(resource) >= minimum) {
                        return resource;
                    }
                }
            }
        }
        throw new AssertionError("No real OTLP cumulative workload count >= " + minimum);
    }

    @Test
    void exportsActualJvmHistogramsAndRecoversAfterReceiver503WithoutChangingProcess() throws InterruptedException {
        var configuration = http.getForObject("/configuration", JsonNode.class);
        assertThat(configuration).isNotNull();
        String identity = configuration.get("jvmRunId").asText();
        for (int i = 0; i < 24; i++) {
            assertThat(http.getForEntity("/work?profile=ALLOCATION&allocationKib=8192", String.class).getStatusCode())
                    .isEqualTo(HttpStatus.OK);
        }
        var resource = awaitCompleted(24);
        assertThat(resource.getResource().getAttributesList()).anySatisfy(attribute -> {
            assertThat(attribute.getKey()).isEqualTo("service.instance.id");
            assertThat(attribute.getValue().getStringValue()).isEqualTo(identity);
        }).anySatisfy(attribute -> {
            assertThat(attribute.getKey()).isEqualTo("k8s.pod.uid");
            assertThat(attribute.getValue().getStringValue()).isEqualTo("otlp-test-pod");
        });
        var metrics = resource.getScopeMetricsList().stream().flatMap(scope -> scope.getMetricsList().stream()).toList();
        assertThat(metrics).anySatisfy(metric -> {
            assertThat(metric.getName()).isEqualTo("jvm.memory.used");
            assertThat(metric.getGauge().getDataPointsCount()).isPositive();
        });
        assertThat(metrics).anySatisfy(metric -> {
            assertThat(metric.getName()).isEqualTo("jvm.gc.pause");
            assertThat(metric.getHistogram().getDataPointsList()).anySatisfy(point -> {
                assertThat(point.getCount()).isPositive();
                assertThat(point.getExplicitBoundsList()).contains(0.001, 0.005, 0.1);
                assertThat(point.getAttributesList()).anySatisfy(attribute -> {
                    assertThat(attribute.getKey()).isEqualTo("jvm_run_id");
                    assertThat(attribute.getValue().getStringValue()).isEqualTo(identity);
                });
            });
        });
        String prometheus = http.getForObject("/actuator/prometheus", String.class);
        assertThat(prometheus).contains("jvm_run_id=\"" + identity + "\"");
        UNAVAILABLE.set(true);
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
        while (REJECTIONS.get() == 0 && System.nanoTime() < deadline) {
            Thread.sleep(50);
        }
        assertThat(REJECTIONS.get()).isPositive();
        for (int i = 0; i < 3; i++) {
            assertThat(http.getForEntity("/work?profile=CPU&cpuIterations=1000", String.class).getStatusCode())
                    .isEqualTo(HttpStatus.OK);
        }
        UNAVAILABLE.set(false);
        assertThat(completed(awaitCompleted(27))).isGreaterThanOrEqualTo(27);
        assertThat(http.getForObject("/configuration", JsonNode.class).get("jvmRunId").asText()).isEqualTo(identity);
    }

    @AfterAll
    void stopExporterBeforeReceiver() {
        otlp.close();
        RECEIVER.stop(0);
    }
}
