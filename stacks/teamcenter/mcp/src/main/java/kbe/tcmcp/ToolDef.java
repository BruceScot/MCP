package kbe.tcmcp;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * One MCP tool: name, description, argument schema, group / tier (read, write, macro, as in catia-mcp) and handler.
 * Arguments are checked against the schema before the handler runs (required, unknown names, basic types).
 */
public final class ToolDef {
    public interface Handler {
        Object call(Args args) throws Exception;
    }

    public final String name;
    public final String group;
    public final String tier;
    public final String description;
    public boolean destructive;
    private final Map<String, Object> properties = new LinkedHashMap<>();
    private final List<String> required = new ArrayList<>();
    private final Map<String, String> types = new LinkedHashMap<>();
    private Handler handler;

    public ToolDef(String name, String group, String tier, String description) {
        this.name = name;
        this.group = group;
        this.tier = tier;
        this.description = description;
    }

    private ToolDef param(String name, Map<String, Object> schema, boolean req) {
        properties.put(name, schema);
        types.put(name, (String) schema.get("type"));
        if (req) required.add(name);
        return this;
    }

    public ToolDef str(String name, String description, boolean req) {
        return param(name, Json.map("type", "string", "description", description), req);
    }

    public ToolDef integer(String name, String description, long dflt) {
        return param(name, Json.map("type", "integer", "description", description, "default", dflt), false);
    }

    public ToolDef strings(String name, String description, boolean req) {
        return param(name, Json.map("type", "array", "items", Json.map("type", "string"), "description", description), req);
    }

    public ToolDef object(String name, String description, boolean req) {
        return param(name, Json.map("type", "object", "additionalProperties", Json.map("type", "string"), "description", description), req);
    }

    public ToolDef destructive() {
        destructive = true;
        return this;
    }

    public ToolDef handler(Handler h) {
        handler = h;
        return this;
    }

    public Map<String, Object> schema() {
        Map<String, Object> s = Json.map("type", "object", "properties", properties, "additionalProperties", false);
        if (!required.isEmpty()) s.put("required", required);
        return s;
    }

    public Map<String, Object> listing() {
        return Json.map(
            "name", name,
            "description", description,
            "inputSchema", schema(),
            "annotations", Json.map(
                "title", name.replaceFirst("^tc_", "").replace('_', ' '),
                "readOnlyHint", "read".equals(tier),
                "destructiveHint", destructive,
                "openWorldHint", false),
            "_meta", Json.map("teamcenter-mcp/group", group, "teamcenter-mcp/tier", tier));
    }

    @SuppressWarnings("unchecked")
    public Object call(Map<String, Object> raw) throws Exception {
        Map<String, Object> a = raw == null ? new LinkedHashMap<>() : raw;
        for (String k : a.keySet()) {
            if (!types.containsKey(k)) throw new ToolError("unknown argument '" + k + "'; valid: " + types.keySet());
        }
        for (String k : required) {
            if (a.get(k) == null) throw new ToolError("missing required argument '" + k + "'");
        }
        for (Map.Entry<String, Object> e : a.entrySet()) {
            Object v = e.getValue();
            if (v == null) continue;
            String t = types.get(e.getKey());
            boolean ok = ("string".equals(t) && v instanceof String)
                || ("integer".equals(t) && v instanceof Number)
                || ("array".equals(t) && v instanceof List)
                || ("object".equals(t) && v instanceof Map);
            if (!ok) throw new ToolError("argument '" + e.getKey() + "' must be " + t);
        }
        return handler.call(new Args(a, properties));
    }

    /** Typed access to validated arguments, with the schema defaults. */
    public static final class Args {
        private final Map<String, Object> a;
        private final Map<String, Object> props;

        Args(Map<String, Object> a, Map<String, Object> props) {
            this.a = a;
            this.props = props;
        }

        @SuppressWarnings("unchecked")
        private Object dflt(String k) {
            Object p = props.get(k);
            return p instanceof Map ? ((Map<String, Object>) p).get("default") : null;
        }

        public String str(String k) {
            Object v = a.get(k);
            return v == null ? null : (String) v;
        }

        public String str(String k, String dflt) {
            String v = str(k);
            return v == null || v.isEmpty() ? dflt : v;
        }

        public long integer(String k) {
            Object v = a.containsKey(k) ? a.get(k) : dflt(k);
            return v == null ? 0 : ((Number) v).longValue();
        }

        @SuppressWarnings("unchecked")
        public List<String> strings(String k) {
            Object v = a.get(k);
            List<String> out = new ArrayList<>();
            if (v != null) for (Object o : (List<Object>) v) out.add(String.valueOf(o));
            return out;
        }

        @SuppressWarnings("unchecked")
        public Map<String, String> object(String k) {
            Map<String, String> out = new LinkedHashMap<>();
            Object v = a.get(k);
            if (v != null) for (Map.Entry<String, Object> e : ((Map<String, Object>) v).entrySet()) out.put(e.getKey(), String.valueOf(e.getValue()));
            return out;
        }
    }
}
