package ru.shurpaev.diploma;

import java.util.ArrayDeque;
import java.util.Deque;

public final class RetentionStore {
    private final long capacityBytes;
    private final Deque<byte[]> blocks = new ArrayDeque<>();
    private long bytes;

    public RetentionStore(long capacityBytes) {
        if (capacityBytes <= 0) {
            throw new IllegalArgumentException("Retention capacity must be positive");
        }
        this.capacityBytes = capacityBytes;
    }

    public synchronized void add(byte[] block) {
        if (block.length > capacityBytes) {
            throw new IllegalArgumentException("Retained block exceeds capacity");
        }
        while (bytes + block.length > capacityBytes) {
            bytes -= blocks.removeFirst().length;
        }
        blocks.addLast(block);
        bytes += block.length;
    }

    public synchronized long bytes() {
        return bytes;
    }

    public synchronized long clear() {
        long released = bytes;
        blocks.clear();
        bytes = 0;
        return released;
    }
}
