package ru.shurpaev.diploma;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterEach;

import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.junit.jupiter.api.Assertions.assertTimeoutPreemptively;

class WorkloadServiceTest {
    private static final WorkloadLimits LIMITS = new WorkloadLimits(4096, 1024, 100000, 1, 1);

    private SimpleMeterRegistry registry;

    @BeforeEach
    void initializeRegistry() {
        registry = new SimpleMeterRegistry();
    }

    @AfterEach
    void closeRegistry() {
        registry.close();
    }

    @Test
    void realAllocationAndCpuWorkAreDeterministicAndCounted() {
        {
            var service = new WorkloadService(LIMITS, registry);
            var request = new WorkRequest(WorkRequest.Profile.MIXED, 2, 1, 100, 0, 19);
            var first = service.process(request);
            var second = service.process(request);
            assertThat(first).isEqualTo(second);
            assertThat(first.allocatedBytes()).isEqualTo(2048);
            assertThat(first.cpuIterations()).isEqualTo(100);
            assertThat(registry.get("workload.allocated.bytes").counter().count()).isEqualTo(4096);
            assertThat(registry.get("workload.requests.completed").tag("profile", "MIXED").counter().count()).isEqualTo(2);
            assertThat(registry.get("workload.inflight").gauge().value()).isZero();
        }
    }

    @Test
    void profilesSeparateCpuAndAllocation() {
        {
            var service = new WorkloadService(LIMITS, registry);
            var cpu = service.process(new WorkRequest(WorkRequest.Profile.CPU, 4, 1, 100, 0, 17));
            var allocation = service.process(new WorkRequest(WorkRequest.Profile.ALLOCATION, 4, 1, 100, 0, 17));
            assertThat(cpu.allocatedBytes()).isZero();
            assertThat(cpu.cpuIterations()).isEqualTo(100);
            assertThat(allocation.allocatedBytes()).isEqualTo(4096);
            assertThat(allocation.cpuIterations()).isZero();
        }
    }

    @Test
    void partialBlocksAndRetentionAreAccountedExactly() {
        {
            var service = new WorkloadService(LIMITS, registry);
            var result = service.process(new WorkRequest(WorkRequest.Profile.RETENTION, 3, 2, 0, 1, 17));
            assertThat(result.allocatedBytes()).isEqualTo(3072);
            assertThat(result.retainedBytes()).isEqualTo(1024);
            assertThat(service.clearRetained()).isEqualTo(1024);
            assertThat(registry.get("workload.retained.bytes").gauge().value()).isZero();
        }
    }

    @Test
    void invalidRequestsDoNotConsumePermits() {
        {
            var service = new WorkloadService(LIMITS, registry);
            for (var request : new WorkRequest[] {
                    new WorkRequest(WorkRequest.Profile.MIXED, -1, 1, 0, 0, 1),
                    new WorkRequest(WorkRequest.Profile.MIXED, 4097, 1, 0, 0, 1),
                    new WorkRequest(WorkRequest.Profile.MIXED, 1, 0, 0, 0, 1),
                    new WorkRequest(WorkRequest.Profile.MIXED, 1, 1, 100001, 0, 1),
                    new WorkRequest(WorkRequest.Profile.CPU, 1, 1, 0, 1, 1),
                    new WorkRequest(WorkRequest.Profile.RETENTION, 1, 1, 0, 2, 1) }) {
                assertThatIllegalArgumentException().isThrownBy(() -> service.process(request));
            }
            assertThat(service.process(new WorkRequest(WorkRequest.Profile.CPU, 0, 1, 1, 0, 17)).cpuIterations()).isEqualTo(1);
        }
    }

    @Test
    void concurrentLimitReturnsExplicitRejectionWithoutQueueing() {
        assertTimeoutPreemptively(java.time.Duration.ofSeconds(5), () -> {
            try (var executor = Executors.newSingleThreadExecutor()) {
                var store = new RetentionStore(1024 * 1024);
                var service = new WorkloadService(LIMITS, registry, store);
                java.util.concurrent.Future<WorkloadService.WorkResult> running;
                synchronized (store) {
                    running = executor.submit(() -> service.process(
                            new WorkRequest(WorkRequest.Profile.RETENTION, 1, 1, 0, 1, 17)));
                    long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
                    while (registry.get("workload.inflight").gauge().value() != 1 && System.nanoTime() < deadline) {
                        Thread.onSpinWait();
                    }
                    assertThat(registry.get("workload.inflight").gauge().value()).isEqualTo(1);
                    assertThatThrownBy(() -> service.process(
                            new WorkRequest(WorkRequest.Profile.CPU, 0, 1, 1, 0, 17)))
                            .isInstanceOf(WorkloadService.CapacityExceededException.class);
                }
                assertThat(running.get(2, TimeUnit.SECONDS).retainedBytes()).isEqualTo(1024);
                assertThat(registry.get("workload.requests.rejected").counter().count()).isEqualTo(1);
                assertThat(registry.get("workload.inflight").gauge().value()).isZero();
            }
        });
    }
}
