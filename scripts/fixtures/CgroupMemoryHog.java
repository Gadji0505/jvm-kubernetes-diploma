import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;

/** Bounded fault stimulus, run only inside the dedicated memory-limited smoke container. */
public final class CgroupMemoryHog {
    public static void main(String[] args) throws Exception {
        Files.writeString(Path.of("/proc/self/oom_score_adj"), "1000");
        var blocks = new ArrayList<ByteBuffer>();
        for (int i = 0; i < 64; i++) {
            ByteBuffer block = ByteBuffer.allocateDirect(16 * 1024 * 1024);
            for (int offset = 0; offset < block.capacity(); offset += 4096) block.put(offset, (byte) 1);
            blocks.add(block);
            System.out.println("touchedMiB=" + (i + 1) * 16);
        }
        throw new IllegalStateException("Expected cgroup OOM did not occur within 1GiB stimulus");
    }
}
