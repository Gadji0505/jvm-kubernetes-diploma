package ru.shurpaev.diploma;

public record WorkRequest(Profile profile, int allocationKib, int blockKib,
                          int cpuIterations, int retainKib, long seed) {
    public enum Profile { CPU, ALLOCATION, MIXED, RETENTION }

    public void validate(WorkloadLimits limits) {
        if (profile == null || allocationKib < 0 || allocationKib > limits.maxAllocationKib()
                || blockKib < 1 || blockKib > limits.maxBlockKib()
                || cpuIterations < 0 || cpuIterations > limits.maxCpuIterations()
                || retainKib < 0 || retainKib > allocationKib) {
            throw new IllegalArgumentException("Workload parameters exceed configured bounds");
        }
        if (profile != Profile.RETENTION && retainKib != 0) {
            throw new IllegalArgumentException("retainKib requires RETENTION profile");
        }
    }
}
