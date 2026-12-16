package kbe.tcmcp;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * MCP over stdio (newline-delimited JSON-RPC 2.0): initialize, tools/list, tools/call, ping.
 * stdout carries only protocol messages; logs go to stderr.
 */
public final class McpServer {
    static final String PROTOCOL = "2025-06-18";
    private final Map<String, ToolDef> tools = new LinkedHashMap<>();
    private final String version;
    private final String instructions;

    public McpServer(List<ToolDef> defs, String version, String instructions) {
        for (ToolDef t : defs) tools.put(t.name, t);
        this.version = version;
        this.instructions = instructions;
    }

    public void serve(InputStream in, OutputStream outStream) throws IOException {
        BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(outStream, false, "UTF-8");
        String line;
        while ((line = r.readLine()) != null) {
            if (line.trim().isEmpty()) continue;
            Map<String, Object> reply = handle(line);
            if (reply != null) {
                out.print(Json.write(reply));
                out.print('\n');
                out.flush();
            }
        }
    }

    @SuppressWarnings("unchecked")
    Map<String, Object> handle(String line) {
        Map<String, Object> msg;
        try {
            msg = (Map<String, Object>) Json.parse(line);
        } catch (RuntimeException ex) {
            return error(null, -32700, "parse error: " + ex.getMessage());
        }
        Object id = msg.get("id");
        String method = (String) msg.get("method");
        if (method == null) return null; // a response to us: we send no requests
        if (id == null) return null; // notification (notifications/initialized, cancelled ...)
        Map<String, Object> params = msg.get("params") instanceof Map ? (Map<String, Object>) msg.get("params") : new LinkedHashMap<>();
        switch (method) {
            case "initialize":
                Object pv = params.get("protocolVersion");
                return result(id, Json.map(
                    "protocolVersion", pv != null ? pv : PROTOCOL,
                    "capabilities", Json.map("tools", Json.map("listChanged", false)),
                    "serverInfo", Json.map("name", "teamcenter-mcp", "version", version),
                    "instructions", instructions));
            case "ping":
                return result(id, new LinkedHashMap<>());
            case "tools/list":
                List<Object> list = new ArrayList<>();
                for (ToolDef t : tools.values()) list.add(t.listing());
                return result(id, Json.map("tools", list));
            case "tools/call":
                return result(id, call((String) params.get("name"), (Map<String, Object>) params.get("arguments")));
            default:
                return error(id, -32601, "method not found: " + method);
        }
    }

    Map<String, Object> call(String name, Map<String, Object> args) {
        ToolDef t = tools.get(name);
        if (t == null) return toolError("unknown tool " + name);
        long t0 = System.currentTimeMillis();
        try {
            Object out = t.call(args);
            Map<String, Object> structured = out instanceof Map ? castMap(out) : Json.map("result", out);
            Log.info(name + " ok in " + (System.currentTimeMillis() - t0) + " ms");
            return Json.map(
                "content", List.of(Json.map("type", "text", "text", Json.write(structured))),
                "structuredContent", structured,
                "isError", false);
        } catch (ToolError ex) {
            Log.info(name + ": " + ex.getMessage());
            return toolError(ex.getMessage());
        } catch (Throwable ex) {
            Log.error(name + " crashed", ex);
            return toolError(name + " failed: " + Errors.describe(ex));
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> castMap(Object o) {
        return (Map<String, Object>) o;
    }

    private static Map<String, Object> toolError(String text) {
        return Json.map("content", List.of(Json.map("type", "text", "text", text)), "isError", true);
    }

    private static Map<String, Object> result(Object id, Object result) {
        return Json.map("jsonrpc", "2.0", "id", id, "result", result);
    }

    private static Map<String, Object> error(Object id, int code, String message) {
        return Json.map("jsonrpc", "2.0", "id", id, "error", Json.map("code", code, "message", message));
    }
}
