package kbe.tcmcp;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** The tool list. Group / tier work as in catia-mcp: read tools are safe for verification, write and macro need consent. */
public final class Tools {
    private Tools() {
    }

    static final String PROPS_DESC = "Property names to return (default: object_string, object_type, object_name).";

    public static List<ToolDef> all(Config cfg, SoaBackend tc, Tracked tracked, Runner runner) {
        List<ToolDef> t = new ArrayList<>();
        t.add(new ToolDef("tc_status", "session", "read",
            "Teamcenter connection status: logs in with the node's configured account if needed and reports the user.")
            .handler(a -> {
                Map<String, Object> out = cfg.describe();
                out.putAll(tc.status());
                out.put("tracked_count", tracked.all().size());
                return out;
            }));
        t.add(new ToolDef("tc_list_queries", "query", "read", "List the saved queries (name, description) available to the user.")
            .handler(a -> tc.listQueries()));
        t.add(new ToolDef("tc_query", "query", "read",
            "Run a saved query. entries maps query entry names (as shown in the query dialog, e.g. 'Item ID') to values; "
                + "* and ? are wildcards. Returns objects with the requested properties.")
            .str("query", "Saved query name, e.g. 'Item ID'.", true)
            .object("entries", "Entry name -> value, e.g. {\"Item ID\": \"0001*\"}.", true)
            .integer("max", "Maximum number of objects.", 50)
            .strings("properties", PROPS_DESC, false)
            .handler(a -> tc.query(a.str("query"), a.object("entries"), (int) Math.max(1, Math.min(500, a.integer("max"))),
                a.strings("properties"))));
        t.add(new ToolDef("tc_find_item", "query", "read",
            "Find Items by item ID (wildcards allowed) through the configured item query.")
            .str("item_id", "Item ID, e.g. 000123 or 0001*.", true)
            .strings("properties", PROPS_DESC, false)
            .handler(a -> tc.findItem(a.str("item_id"), a.strings("properties"))));
        t.add(new ToolDef("tc_get_properties", "data", "read", "Read properties of objects by UID.")
            .strings("uids", "Object UIDs.", true)
            .strings("properties", PROPS_DESC, false)
            .handler(a -> tc.properties(a.strings("uids"), a.strings("properties"))));
        t.add(new ToolDef("tc_create_item", "data", "write",
            "Create an Item with its first revision (in the configured test folder, else the user's home folder). "
                + "The new objects are tracked and can be removed with tc_delete_objects.")
            .str("name", "Object name.", true)
            .str("item_id", "Item ID; empty = let Teamcenter assign one.", false)
            .str("type", "Item type, default Item.", false)
            .str("description", "Description.", false)
            .handler(a -> {
                Map<String, Object> out = tc.createItem(a.str("item_id"), a.str("name"), a.str("type", "Item"), a.str("description"));
                tracked.add((String) out.get("item_uid"));
                tracked.add((String) out.get("revision_uid"));
                return out;
            }));
        t.add(new ToolDef("tc_delete_objects", "data", "write",
            "Delete objects that were created through this server (tc_create_item or CREATED lines of tc_run_program). "
                + "Any other UID is refused, so production data cannot be deleted.")
            .strings("uids", "UIDs to delete (must be tracked; see tc_list_tracked).", true)
            .destructive()
            .handler(a -> {
                List<String> uids = a.strings("uids");
                for (String u : uids) {
                    if (!tracked.contains(u)) throw new ToolError(u + " was not created through teamcenter-mcp; refusing to delete it");
                }
                Map<String, Object> out = tc.delete(uids);
                @SuppressWarnings("unchecked")
                List<String> gone = (List<String>) out.get("deleted");
                tracked.remove(gone);
                return out;
            }));
        t.add(new ToolDef("tc_list_tracked", "data", "read", "UIDs created through this server (candidates for cleanup).")
            .handler(a -> Json.map("uids", tracked.all())));
        t.add(new ToolDef("tc_run_program", "program", "macro",
            "Run a compiled KBE Java program (classes folder or jar inside the workdir) with the SOA client libraries. "
                + "The program logs in from the node's account; returns exit code, output and log. "
                + "Objects it reports as 'CREATED <uid>' log lines become tracked. Never raises for failures of the program.")
            .str("path", "Classes folder or .jar inside the workdir.", true)
            .str("main_class", "Main class, default KbeMain.", false)
            .strings("args", "Program arguments; '{log}' is replaced by the resolved log_path.", false)
            .str("log_path", "Log file the program writes (inside the workdir, must not exist yet).", false)
            .integer("timeout_s", "Kill the program after this many seconds.", cfg.timeoutS)
            .handler(a -> runner.run(a.str("path"), a.str("main_class", "KbeMain"), a.strings("args"), a.str("log_path"),
                Math.max(1, Math.min(3600, a.integer("timeout_s"))))));
        return t;
    }
}
