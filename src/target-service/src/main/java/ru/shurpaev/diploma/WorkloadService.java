package ru.shurpaev.diploma;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Autowired;

import java.time.Duration;
import java.util.EnumMap;
import java.util.Map;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;

@Service
public final class WorkloadService {
    private final WorkloadLimits limits;
    private final RetentionStore retained;
    private final Semaphore permits;
    private final AtomicInteger inflight = new AtomicInteger();
    private final Counter rejected;
    private final Counter allocated;
    private final Map<WorkRequest.Profile, Counter> completed = new EnumMap<>(WorkRequest.Profile.class);
    private final Map<WorkRequest.Profile, Timer> timers = new EnumMap<>(WorkRequest.Profile.class);
    private final MeterRegistry registry;
    private volatile byte[] lastAllocation = new byte[0];

    @Autowired
    public WorkloadService(WorkloadLimits limits, MeterRegistry registry) {
        this(limits, registry, new RetentionStore(limits.retainedCapacityMib() * 1024L * 1024L));
    }

    WorkloadService(WorkloadLimits limits, MeterRegistry registry, RetentionStore retained) {
        this.limits = limits;
        this.registry = registry;
        this.retained = retained;
        this.permits = new Semaphore(limits.maxInflight(), true);
        this.rejected = registry.counter("workload.requests.rejected");
        this.allocated = Counter.builder("workload.allocated.bytes").baseUnit("bytes").register(registry);
        Gauge.builder("workload.inflight", inflight, AtomicInteger::get).register(registry);
        Gauge.builder("workload.retained.bytes", retained, RetentionStore::bytes).baseUnit("bytes").register(registry);
        for (WorkRequest.Profile profile : WorkRequest.Profile.values()) {
            completed.put(profile, registry.counter("workload.requests.completed", "profile", profile.name()));
            timers.put(profile, Timer.builder("workload.duration").tag("profile", profile.name())
                    .publishPercentileHistogram()
                    .serviceLevelObjectives(Duration.ofMillis(10), Duration.ofMillis(50), Duration.ofMillis(100),
                            Duration.ofMillis(200), Duration.ofMillis(500), Duration.ofSeconds(1), Duration.ofSeconds(5))
                    .register(registry));
        }
    }

    public WorkResult process(WorkRequest request) {
        request.validate(limits);
        if (!permits.tryAcquire()) {
            rejected.increment();
            throw new CapacityExceededException();
        }
        inflight.incrementAndGet();
        Timer.Sample sample = Timer.start(registry);
        try {
            int allocationBytes = request.profile() == WorkRequest.Profile.CPU ? 0 : Math.multiplyExact(request.allocationKib(), 1024);
            int cpuIterations = request.profile() == WorkRequest.Profile.ALLOCATION ? 0 : request.cpuIterations();
            int retainRemaining = request.profile() == WorkRequest.Profile.RETENTION ? Math.multiplyExact(request.retainKib(), 1024) : 0;
            long checksum = request.seed();
            int remaining = allocationBytes;
            while (remaining > 0) {
                int size = Math.min(Math.multiplyExact(request.blockKib(), 1024), remaining);
                if (retainRemaining > 0) {
                    size = Math.min(size, retainRemaining);
                    size = (int) Math.min(size, limits.retainedCapacityMib() * 1024L * 1024L);
                }
                byte[] block = new byte[size];
                for (int offset = 0; offset < block.length; offset += 64) {
                    block[offset] = (byte) (checksum + offset);
                    checksum = checksum * 31 + block[offset];
                }
                lastAllocation = block; // Volatile escape prevents eliminating the allocation workload.
                if (retainRemaining > 0) {
                    retained.add(block);
                    retainRemaining -= size;
                }
                allocated.increment(size);
                remaining -= size;
            }
            for (int i = 0; i < cpuIterations; i++) {
                checksum ^= checksum << 13;
                checksum ^= checksum >>> 7;
                checksum ^= checksum << 17;
                checksum += 0x9E3779B97F4A7C15L;
            }
            completed.get(request.profile()).increment();
            return new WorkResult(request.profile(), allocationBytes, cpuIterations, retained.bytes(), checksum);
        } finally {
            sample.stop(timers.get(request.profile()));
            inflight.decrementAndGet();
            permits.release();
        }
    }

    public long clearRetained() {
        lastAllocation = new byte[0];
        return retained.clear();
    }

    public record WorkResult(WorkRequest.Profile profile, long allocatedBytes, int cpuIterations,
                             long retainedBytes, long checksum) { }

    public static final class CapacityExceededException extends RuntimeException {
        private static final long serialVersionUID = 1L;

        CapacityExceededException() {
            super("The configured concurrent workload limit is reached");
        }
    }
}
