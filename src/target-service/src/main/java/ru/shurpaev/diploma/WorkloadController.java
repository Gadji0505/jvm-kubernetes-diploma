package ru.shurpaev.diploma;

import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.lang.management.ManagementFactory;
import java.util.List;
import java.util.Map;

@RestController
public final class WorkloadController {
    private final WorkloadService service;
    private final String jvmRunId;
    private final CgroupMemoryEvents memoryEvents;

    public WorkloadController(WorkloadService service, JvmIdentity identity, CgroupMemoryEvents memoryEvents) {
        this.service = service;
        this.jvmRunId = identity.value();
        this.memoryEvents = memoryEvents;
    }

    @GetMapping("/work")
    public WorkloadService.WorkResult work(
            @RequestParam(defaultValue = "MIXED") WorkRequest.Profile profile,
            @RequestParam(defaultValue = "1024") int allocationKib,
            @RequestParam(defaultValue = "64") int blockKib,
            @RequestParam(defaultValue = "10000") int cpuIterations,
            @RequestParam(defaultValue = "0") int retainKib,
            @RequestParam(defaultValue = "17") long seed) {
        return service.process(new WorkRequest(profile, allocationKib, blockKib, cpuIterations, retainKib, seed));
    }

    @DeleteMapping("/retained")
    public Map<String, Long> clearRetained() {
        return Map.of("releasedBytes", service.clearRetained());
    }

    @GetMapping("/configuration")
    public RuntimeConfiguration configuration() {
        var heap = ManagementFactory.getMemoryMXBean().getHeapMemoryUsage();
        List<String> collectors = ManagementFactory.getGarbageCollectorMXBeans().stream()
                .map(bean -> bean.getName()).toList();
        return new RuntimeConfiguration(jvmRunId, Runtime.version().toString(), heap.getInit(), heap.getMax(),
                Runtime.getRuntime().availableProcessors(), collectors, memoryEvents.snapshot());
    }

    public record RuntimeConfiguration(String jvmRunId, String javaVersion, long initialHeapBytes,
                                       long maximumHeapBytes, int availableProcessors, List<String> collectors,
                                       CgroupMemoryEvents.MemoryEvents memoryEvents) { }
}
