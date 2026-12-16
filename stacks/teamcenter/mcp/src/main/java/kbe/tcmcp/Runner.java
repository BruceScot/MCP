package kbe.tcmcp;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * tc_run_program: runs a compiled KBE Java program (classes directory or jar inside the workdir) with the SOA
 * client libraries on the class path. The program logs in itself from KBE_TC_* environment variables (the
 * password only ever travels in the child's environment), writes the KBE log and reports new objects as
 * "CREATED uid" lines, which are added to the tracked set.
 */
public final class Runner {
    public static final String LOG_PLACEHOLDER = "{log}";
    static final int MAX_LOG_CHARS = 20000;
    private static final Pattern CREATED = Pattern.compile("^CREATED\\s+(\\S+)", Pattern.MULTILINE);
    private final Config cfg;
    private final Tracked tracked;

    public Runner(Config cfg, Tracked tracked) {
        this.cfg = cfg;
        this.tracked = tracked;
    }

    /** Resolves a path inside the workdir; refuses anything outside it. */
    Path inWorkdir(String p) throws ToolError {
        Path r = cfg.workdir.resolve(p).toAbsolutePath().normalize();
        if (!r.startsWith(cfg.workdir)) throw new ToolError(p + " is outside the workdir " + cfg.workdir);
        return r;
    }

    public Map<String, Object> run(String path, String mainClass, List<String> args, String logPath, long timeoutS)
            throws ToolError, IOException, InterruptedException {
        Path prog = inWorkdir(path);
        if (!Files.exists(prog)) throw new ToolError(path + " does not exist in the workdir");
        Path log = null;
        if (logPath != null && !logPath.isEmpty()) {
            log = inWorkdir(logPath);
            if (Files.exists(log)) throw new ToolError("log file " + logPath + " already exists; use a new name");
            Files.createDirectories(log.getParent());
        }
        if (cfg.soaLibs.isEmpty()) throw new ToolError("TC_MCP_SOA_LIBS is not set (folder with the Teamcenter SOA client jars)");
        String cp = prog + File.pathSeparator + cfg.soaLibs + File.separator + "*";
        List<String> cmd = new ArrayList<>(List.of(cfg.java, "-Dfile.encoding=UTF-8", "-cp", cp, mainClass));
        for (String a : args) cmd.add(LOG_PLACEHOLDER.equals(a) && log != null ? log.toString() : a);

        ProcessBuilder pb = new ProcessBuilder(cmd).directory((Files.isDirectory(prog) ? prog : prog.getParent()).toFile());
        Map<String, String> env = pb.environment();
        env.keySet().removeIf(k -> k.startsWith("TC_MCP_") || k.equals("JAVA_TOOL_OPTIONS") || k.equals("_JAVA_OPTIONS"));
        env.put("KBE_TC_HOST", cfg.host);
        env.put("KBE_TC_USER", cfg.user);
        env.put("KBE_TC_PASSWORD", cfg.password());
        env.put("KBE_TC_GROUP", cfg.group);
        env.put("KBE_TC_ROLE", cfg.role);
        env.put("KBE_TC_LOCALE", cfg.locale);
        env.put("KBE_TC_ITEM_QUERY", cfg.itemQuery);
        env.put("KBE_TC_ITEM_QUERY_ENTRY", cfg.itemQueryEntry);
        if (!cfg.testFolderUid.isEmpty()) env.put("KBE_TC_FOLDER_UID", cfg.testFolderUid);
        if (cfg.simulated()) env.put("KBE_FAKE_TC_STORE", cfg.fakeStore);
        Path outFile = Files.createTempFile(cfg.workdir, "run", ".out");
        Path errFile = Files.createTempFile(cfg.workdir, "run", ".err");
        pb.redirectOutput(outFile.toFile()).redirectError(errFile.toFile());

        Map<String, Object> out = Json.map("program", prog.toString(), "main_class", mainClass);
        long t0 = System.currentTimeMillis();
        try {
            Process proc;
            try {
                proc = pb.start();
            } catch (IOException ex) {
                out.put("ok", false);
                out.put("error", "cannot start java (" + cfg.java + "): " + ex.getMessage());
                return out;
            }
            if (!proc.waitFor(timeoutS, TimeUnit.SECONDS)) {
                proc.destroyForcibly().waitFor(10, TimeUnit.SECONDS);
                out.put("ok", false);
                out.put("error", "timed out after " + timeoutS + "s (killed)");
            } else {
                int code = proc.exitValue();
                out.put("exit_code", code);
                out.put("ok", code == 0);
            }
            out.put("stdout", tail(read(outFile)));
            String stderr = tail(read(errFile));
            out.put("stderr", stderr);
            if (Boolean.FALSE.equals(out.get("ok")) && !out.containsKey("error")) {
                out.put("error", "exit code " + out.get("exit_code")
                    + (stderr.isEmpty() ? "" : ": " + stderr.substring(Math.max(0, stderr.length() - 500))));
            }
        } finally {
            Files.deleteIfExists(outFile);
            Files.deleteIfExists(errFile);
            out.put("duration_s", (System.currentTimeMillis() - t0) / 1000.0);
        }
        if (log != null) {
            out.put("log_path", log.toString());
            String text = Files.exists(log) ? read(log) : "";
            out.put("log", tail(text));
            List<String> created = new ArrayList<>();
            Matcher m = CREATED.matcher(text);
            while (m.find()) {
                created.add(m.group(1));
                tracked.add(m.group(1));
            }
            out.put("created", created);
            Matcher err = Pattern.compile("^ERROR .*$", Pattern.MULTILINE).matcher(text);
            if (Boolean.FALSE.equals(out.get("ok")) && err.find()) out.put("error", err.group().trim());
        }
        return out;
    }

    private static String read(Path p) throws IOException {
        return new String(Files.readAllBytes(p), StandardCharsets.UTF_8).replace("﻿", "");
    }

    private static String tail(String s) {
        return s.length() <= MAX_LOG_CHARS ? s : s.substring(s.length() - MAX_LOG_CHARS);
    }
}
