import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;

/** Bounded fault stimulus, run only inside an attested memory-limited test container. */
public final class CgroupMemoryHog {
    public static void main(String[] args) throws Exception {
        if (args.length > 1) {
            throw new IllegalArgumentException("Expected at most one maximum MiB argument");
        }
        int maximumMib = args.length == 0 ? 1024 : Integer.parseInt(args[0]);
        if (maximumMib < 16 || maximumMib > 2048 || maximumMib % 16 != 0) {
            throw new IllegalArgumentException("Maximum stimulus must be a multiple of 16MiB within [16,2048]");
        }
        Files.writeString(Path.of("/proc/self/oom_score_adj"), "1000");
        var blocks = new ArrayList<ByteBuffer>();
        for (int i = 0; i < maximumMib / 16; i++) {
            ByteBuffer block = ByteBuffer.allocateDirect(16 * 1024 * 1024);
            for (int offset = 0; offset < block.capacity(); offset += 4096) block.put(offset, (byte) 1);
            blocks.add(block);
            System.out.println("touchedMiB=" + (i + 1) * 16);
        }
        throw new IllegalStateException("Expected cgroup OOM did not occur within " + maximumMib + "MiB stimulus");
    }
}
