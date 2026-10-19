package ru.shurpaev.diploma;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

@Validated
@ConfigurationProperties("workload")
public record WorkloadLimits(
        @Min(1) @Max(262144) int maxAllocationKib,
        @Min(1) @Max(8192) int maxBlockKib,
        @Min(1) @Max(100000000) int maxCpuIterations,
        @Min(1) @Max(512) int retainedCapacityMib,
        @Min(1) @Max(256) int maxInflight) {
    public WorkloadLimits {
        if (maxAllocationKib < 1 || maxBlockKib < 1 || maxCpuIterations < 1
                || retainedCapacityMib < 1 || maxInflight < 1) {
            throw new IllegalArgumentException("Workload limits must be positive");
        }
    }
}
