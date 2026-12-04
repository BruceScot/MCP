package kbe.tcmcp;

/**
 * teamcenter-mcp: MCP server (stdio) for Teamcenter through the SOA Java client.
 * Usage: java -cp teamcenter-mcp.jar;SOA_LIBS/* kbe.tcmcp.Main [--check | --version]
 */
public final class Main {
    public static final String VERSION = "0.1.0";

    private Main() {
    }

    public static void main(String[] args) throws Exception {
        if (args.length > 0 && "--version".equals(args[0])) {
            System.out.println("teamcenter-mcp " + VERSION);
            return;
        }
        Config cfg = new Config();
        if (cfg.simulated()) System.setProperty("kbe.fake.tc.store", cfg.fakeStore);
        SoaBackend tc = new SoaBackend(cfg);
        if (args.length > 0 && "--check".equals(args[0])) {
            int code = 0;
            try {
                System.out.println(Json.write(cfg.describe()));
                System.out.println(Json.write(tc.status()));
                System.out.println(Json.write(tc.listQueries()));
                System.out.println("OK");
            } catch (ToolError ex) {
                System.out.println("FAILED: " + ex.getMessage());
                code = 1;
            } finally {
                tc.logout();
            }
            System.exit(code);
        }
        Tracked tracked = new Tracked(cfg.workdir);
        McpServer server = new McpServer(Tools.all(cfg, tc, tracked, new Runner(cfg, tracked)), VERSION,
            "Teamcenter (SOA) tools. Find objects with tc_find_item / tc_query, read them with tc_get_properties. "
                + "Objects created here are tracked; tc_delete_objects deletes only tracked objects.");
        Runtime.getRuntime().addShutdownHook(new Thread(tc::logout));
        Log.info("teamcenter-mcp " + VERSION + " host=" + cfg.host + " workdir=" + cfg.workdir + (cfg.simulated() ? " (simulator)" : ""));
        server.serve(System.in, System.out);
    }
}
