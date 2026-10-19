package ru.shurpaev.diploma;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.UUID;

@Component
public final class JvmIdentity {
    private final String value;

    public JvmIdentity(@Value("${JVM_RUN_ID:local}") String prefix) {
        if (!prefix.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")) {
            throw new IllegalArgumentException("JVM_RUN_ID prefix must be a bounded identifier");
        }
        this.value = prefix + "-" + UUID.randomUUID();
    }

    public String value() {
        return value;
    }
}
