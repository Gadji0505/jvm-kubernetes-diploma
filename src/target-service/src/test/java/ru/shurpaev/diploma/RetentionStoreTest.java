package ru.shurpaev.diploma;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;

class RetentionStoreTest {
    @Test
    void evictsOldestBlocksAndNeverExceedsCapacity() {
        var store = new RetentionStore(10);
        store.add(new byte[6]);
        store.add(new byte[4]);
        assertThat(store.bytes()).isEqualTo(10);
        store.add(new byte[5]);
        assertThat(store.bytes()).isEqualTo(9);
        assertThat(store.clear()).isEqualTo(9);
        assertThat(store.bytes()).isZero();
    }

    @Test
    void rejectsImpossibleCapacityAndOversizedBlocks() {
        assertThatIllegalArgumentException().isThrownBy(() -> new RetentionStore(0));
        var store = new RetentionStore(10);
        assertThatIllegalArgumentException().isThrownBy(() -> store.add(new byte[11]));
        assertThat(store.bytes()).isZero();
    }

    @Test
    void concurrentRetentionBalancesAccounting() throws Exception {
        var store = new RetentionStore(512);
        try (var executor = Executors.newFixedThreadPool(8)) {
            var tasks = new ArrayList<Callable<Void>>();
            for (int thread = 0; thread < 8; thread++) {
                tasks.add(() -> {
                    for (int i = 0; i < 1000; i++) {
                        store.add(new byte[32]);
                    }
                    return null;
                });
            }
            for (var future : executor.invokeAll(tasks)) {
                future.get();
            }
        }
        assertThat(store.bytes()).isEqualTo(512);
    }
}
