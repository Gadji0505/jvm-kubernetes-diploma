package ru.shurpaev.diploma;

import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;

class JvmIdentityTest {
    @Test
    void sameEnvironmentPrefixStillProducesDifferentProcessIdentities() {
        var first = new JvmIdentity("same-pod");
        var second = new JvmIdentity("same-pod");
        assertThat(first.value()).startsWith("same-pod-");
        assertThat(first.value()).isNotEqualTo(second.value());
        assertThat(first.value()).isEqualTo(first.value());
    }

    @Test
    void rejectsUnboundedOrUnsafeIdentifiers() {
        for (String prefix : new String[] {"", "unsafe\nname", "x".repeat(129), "name with spaces"}) {
            assertThatIllegalArgumentException().isThrownBy(() -> new JvmIdentity(prefix));
        }
    }
}
