package kbe.tcmcp;

import java.io.IOException;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Properties;

/**
 * Settings from environment variables TC_MCP_*, optionally from a properties file named by TC_MCP_CONFIG
 * (keys without the prefix, e.g. host=...). Environment variables win. The password is never logged; prefer
 * TC_MCP_PASSWORD_FILE (a file only the node's user can read) over TC_MCP_PASSWORD.
 */
public final class Config {
    public final String host;
    public final String user;
    public final String group;
    public final String role;
    public final String locale;
    public final String discriminator;
    public final String soaLibs;
    public final Path workdir;
    public final String itemQuery;
    public final String itemQueryEntry;
    public final String java;
    public final String testFolderUid;
    public final String fakeStore;
    public final int timeoutS;
    private final String password;

    private final Properties file = new Properties();

    public Config() throws IOException {
        String cfg = System.getenv("TC_MCP_CONFIG");
        if (cfg != null && !cfg.isEmpty()) {
            try (Reader r = Files.newBufferedReader(Paths.get(cfg), StandardCharsets.UTF_8)) {
                file.load(r);
            }
        }
        host = get("HOST", "http://localhost:7001/tc");
        user = get("USER", "");
        group = get("GROUP", "");
        role = get("ROLE", "");
        locale = get("LOCALE", "");
        discriminator = get("DISCRIMINATOR", "kbe-teamcenter-mcp");
        soaLibs = get("SOA_LIBS", "");
        workdir = Paths.get(get("WORKDIR", System.getProperty("user.home") + "/kbe-tc-work")).toAbsolutePath().normalize();
        itemQuery = get("ITEM_QUERY", "Item ID");
        itemQueryEntry = get("ITEM_QUERY_ENTRY", "Item ID");
        java = get("JAVA", Paths.get(System.getProperty("java.home"), "bin", "java").toString());
        testFolderUid = get("TEST_FOLDER_UID", "");
        fakeStore = get("FAKE_STORE", "");
        timeoutS = Integer.parseInt(get("TIMEOUT_S", "600"));
        String pwFile = get("PASSWORD_FILE", "");
        if (!pwFile.isEmpty()) {
            password = new String(Files.readAllBytes(Paths.get(pwFile)), StandardCharsets.UTF_8).replace("﻿", "").trim();
        } else {
            password = get("PASSWORD", "");
        }
        Files.createDirectories(workdir);
    }

    private String get(String key, String dflt) {
        String v = System.getenv("TC_MCP_" + key);
        if (v == null || v.isEmpty()) v = file.getProperty(key.toLowerCase());
        return v == null || v.isEmpty() ? dflt : v.trim();
    }

    String password() {
        return password;
    }

    public boolean simulated() {
        return !fakeStore.isEmpty();
    }

    /** Non-secret summary for tc_status and logs. */
    public java.util.Map<String, Object> describe() {
        return Json.map(
            "host", host, "user", user, "group", group, "role", role, "password_set", !password.isEmpty(),
            "workdir", workdir.toString(), "soa_libs", soaLibs, "item_query", itemQuery + " / " + itemQueryEntry,
            "test_folder_uid", testFolderUid, "simulator", simulated());
    }
}
