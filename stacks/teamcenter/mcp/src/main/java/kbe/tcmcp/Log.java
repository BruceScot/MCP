package kbe.tcmcp;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;

/** Logging to stderr (stdout belongs to the MCP protocol). */
public final class Log {
    private static final DateTimeFormatter F = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private Log() {
    }

    public static void info(String msg) {
        System.err.println(LocalDateTime.now().format(F) + " INFO teamcenter-mcp: " + msg);
    }

    public static void error(String msg, Throwable t) {
        System.err.println(LocalDateTime.now().format(F) + " ERROR teamcenter-mcp: " + msg + ": " + t);
        t.printStackTrace(System.err);
    }
}
