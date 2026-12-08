// ===================== KBE Teamcenter Java Runtime (provided by the platform, do not edit) =====================
// Java 11. Compile with the Teamcenter SOA client jars on the class path.
// Generated tools implement KbeTool.run() and use the static class Kbe for log, inputs, results and Teamcenter.
// Entry: java -cp classes;<SOA libs>/* KbeMain <logPath> <argText>
// The program logs in with KBE_TC_HOST / KBE_TC_USER / KBE_TC_PASSWORD / KBE_TC_GROUP / KBE_TC_ROLE (set by the node);
// credentials never appear in the code.
import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidCredentialsException;
import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidUserException;
import com.teamcenter.services.strong.core.DataManagementService;
import com.teamcenter.services.strong.core.SessionService;
import com.teamcenter.services.strong.core._2006_03.DataManagement;
import com.teamcenter.services.strong.query.SavedQueryService;
import com.teamcenter.services.strong.query._2006_03.SavedQuery;
import com.teamcenter.soa.SoaConstants;
import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.CredentialManager;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.Folder;
import com.teamcenter.soa.client.model.strong.ImanQuery;
import com.teamcenter.soa.client.model.strong.User;
import com.teamcenter.soa.exceptions.CanceledOperationException;
import com.teamcenter.soa.exceptions.NotLoadedException;
import java.io.IOException;
import java.lang.reflect.InvocationTargetException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

class KbeException extends RuntimeException {
    private static final long serialVersionUID = 1L;

    KbeException(String message) {
        super(message);
    }
}

public final class Kbe {
    private static String logPath = "";
    private static String step = "(start)";
    private static final Map<String, String> ARGS = new LinkedHashMap<>();
    private static Connection conn;
    private static User user;

    private Kbe() {
    }

    // ------------------------------------------------------------------ log, inputs, results

    public static void log(Object message) {
        String line = String.valueOf(message);
        if (logPath.isEmpty()) {
            System.out.println(line);
            return;
        }
        try {
            Files.write(Paths.get(logPath), (line + "\r\n").getBytes(StandardCharsets.UTF_8),
                StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException ex) {
            System.err.println("cannot write log " + logPath + ": " + ex);
        }
    }

    public static void step(String name) {
        step = name;
        log("STEP " + name);
    }

    public static void result(String key, Object value) {
        log("RESULT " + key + "=" + value);
    }

    /** Self-check written into the program: one log line CHECK OK / CHECK FAIL; never stops the program. */
    public static boolean check(String name, boolean ok, String detail) {
        log("CHECK " + (ok ? "OK " : "FAIL ") + name + ": " + (detail == null ? "" : detail));
        return ok;
    }

    public static void message(String message) {
        log("MESSAGE " + message);
    }

    public static void fail(String message) {
        throw new KbeException(message);
    }

    public static String arg(String name, String defaultValue) {
        for (Map.Entry<String, String> e : ARGS.entrySet()) if (e.getKey().equalsIgnoreCase(name)) return e.getValue();
        return defaultValue;
    }

    public static double toNumber(String text) {
        return Double.parseDouble(text.trim().replace(',', '.'));
    }

    // ------------------------------------------------------------------ Teamcenter session

    public static Connection connection() {
        if (conn == null) login();
        return conn;
    }

    public static User user() {
        connection();
        return user;
    }

    private static String env(String name, String dflt) {
        String v = System.getenv(name);
        return v == null || v.isEmpty() ? dflt : v;
    }

    private static void login() {
        final String u = env("KBE_TC_USER", "");
        final String pw = env("KBE_TC_PASSWORD", "");
        final String group = env("KBE_TC_GROUP", "");
        final String role = env("KBE_TC_ROLE", "");
        if (u.isEmpty()) fail("KBE_TC_USER is not set: run the program through the platform node (teamcenter-mcp)");
        CredentialManager cm = new CredentialManager() {
            public int getCredentialType() {
                return SoaConstants.CLIENT_CREDENTIAL_TYPE_STD;
            }

            public String[] getCredentials(InvalidCredentialsException e) throws CanceledOperationException {
                throw new CanceledOperationException(e.getMessage());
            }

            public String[] getCredentials(InvalidUserException e) throws CanceledOperationException {
                return new String[] {u, pw, group, role, "kbe-tool"};
            }

            public void setGroupRole(String g, String r) {
            }

            public void setUserPassword(String a, String b, String c) {
            }
        };
        Connection c = new Connection(env("KBE_TC_HOST", "http://localhost:7001/tc"), cm, SoaConstants.REST, SoaConstants.HTTP);
        try {
            user = SessionService.getService(c).login(u, pw, group, role, env("KBE_TC_LOCALE", ""), "kbe-tool").user;
        } catch (InvalidCredentialsException ex) {
            fail("Teamcenter login failed: " + ex.getMessage());
        }
        conn = c;
    }

    private static void logout() {
        if (conn == null) return;
        try {
            SessionService.getService(conn).logout();
        } catch (Exception ex) {
            System.err.println("logout: " + ex);
        }
        conn = null;
    }

    // ------------------------------------------------------------------ function library

    /** Throws when the call reported partial errors. */
    public static void check(ServiceData sd, String what) {
        if (sd == null || sd.sizeOfPartialErrors() == 0) return;
        List<String> msgs = new ArrayList<>();
        for (int i = 0; i < sd.sizeOfPartialErrors(); i++) msgs.add(String.join(" / ", sd.getPartialError(i).getMessages()));
        fail(what + " failed: " + String.join("; ", msgs));
    }

    public static ModelObject[] load(String... uids) {
        ServiceData sd = DataManagementService.getService(connection()).loadObjects(uids);
        check(sd, "loadObjects");
        ModelObject[] out = new ModelObject[sd.sizeOfPlainObjects()];
        for (int i = 0; i < out.length; i++) out[i] = sd.getPlainObject(i);
        return out;
    }

    public static void getProperties(ModelObject[] objects, String... names) {
        check(DataManagementService.getService(connection()).getProperties(objects, names), "getProperties");
    }

    /** Displayable value of a property; loads it first if needed. */
    public static String prop(ModelObject obj, String name) {
        try {
            return obj.getPropertyDisplayableValue(name);
        } catch (NotLoadedException ex) {
            getProperties(new ModelObject[] {obj}, name);
            try {
                return obj.getPropertyDisplayableValue(name);
            } catch (NotLoadedException ex2) {
                throw new KbeException("property " + name + " cannot be loaded: " + ex2.getMessage());
            }
        }
    }

    /** Runs a saved query; entries and values pair up, e.g. query("Item ID", new String[]{"Item ID"}, new String[]{"0001*"}, 50). */
    public static ModelObject[] query(String queryName, String[] entries, String[] values, int max) {
        SavedQuery.GetSavedQueriesResponse all = SavedQueryService.getService(connection()).getSavedQueries();
        ImanQuery q = null;
        for (SavedQuery.SavedQueryObject o : all.queries) if (queryName.equals(o.name)) q = o.query;
        if (q == null) fail("saved query not found: " + queryName);
        com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput in =
            new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput();
        in.query = q;
        in.entries = entries;
        in.values = values;
        in.maxNumToReturn = max;
        com.teamcenter.services.strong.query._2007_06.SavedQuery.ExecuteSavedQueriesResponse r =
            SavedQueryService.getService(connection()).executeSavedQueries(
                new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput[] {in});
        check(r.serviceData, "query " + queryName);
        com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults res = r.arrayOfResults[0];
        if (res.objects != null && res.objects.length == res.numOfObjects) return res.objects;
        return res.numOfObjects == 0 ? new ModelObject[0] : load(res.objectUIDS);
    }

    /** The Item with this item ID, or null. Uses the node's item query (default "Item ID"). */
    public static ModelObject findItem(String itemId) {
        ModelObject[] r = query(env("KBE_TC_ITEM_QUERY", "Item ID"), new String[] {env("KBE_TC_ITEM_QUERY_ENTRY", "Item ID")},
            new String[] {itemId}, 2);
        return r.length == 0 ? null : r[0];
    }

    /** Folder for new objects: the node's test folder (KBE_TC_FOLDER_UID) if set, else the user's home folder. */
    public static ModelObject targetFolder() {
        String uid = env("KBE_TC_FOLDER_UID", "");
        if (!uid.isEmpty()) return load(uid)[0];
        prop(user(), "home_folder");
        try {
            Folder f = user().get_home_folder();
            return f;
        } catch (NotLoadedException ex) {
            throw new KbeException("home folder not loaded: " + ex.getMessage());
        }
    }

    /** Creates an Item with its first revision in targetFolder(); reports both as created. Empty itemId = assigned. */
    public static DataManagement.CreateItemsOutput createItem(String itemId, String name, String type, String description) {
        DataManagement.ItemProperties p = new DataManagement.ItemProperties();
        p.clientId = "kbe";
        p.itemId = itemId == null ? "" : itemId;
        p.revId = "";
        p.name = name;
        p.type = type == null || type.isEmpty() ? "Item" : type;
        p.description = description == null ? "" : description;
        DataManagement.CreateItemsResponse r = DataManagementService.getService(connection())
            .createItems(new DataManagement.ItemProperties[] {p}, targetFolder(), "contents");
        check(r.serviceData, "createItems");
        if (r.output == null || r.output.length == 0) fail("createItems returned nothing");
        created(r.output[0].item);
        created(r.output[0].itemRev);
        return r.output[0];
    }

    /** Report an object the tool created (the test run tracks it and can delete it afterwards). */
    public static void created(ModelObject obj) {
        log("CREATED " + obj.getUid());
    }

    // ------------------------------------------------------------------ host

    /** Called by KbeMain: init, log in, run the tool, log out. Returns the process exit code. */
    static int host(String[] argv, Runnable body) {
        logPath = argv.length > 0 ? argv[0] : "";
        ARGS.clear();
        for (String item : (argv.length > 1 ? argv[1] : "").split(";")) {
            int pos = item.indexOf('=');
            if (pos > 0) ARGS.put(item.substring(0, pos).trim(), item.substring(pos + 1));
        }
        log("START");
        try {
            body.run();
            log("END OK");
            return 0;
        } catch (Throwable e) {
            Throwable inner = e;
            while ((inner instanceof InvocationTargetException || inner instanceof WrappedException) && inner.getCause() != null) {
                inner = inner.getCause();
            }
            String msg = inner.getMessage() == null ? "" : inner.getMessage();
            log("ERROR step=[" + step + "] " + inner.getClass().getSimpleName() + ": " + msg.replace('\n', ' '));
            return 1;
        } finally {
            logout();
        }
    }

    /** Lets KbeMain call a run() that throws checked exceptions. */
    static final class WrappedException extends RuntimeException {
        private static final long serialVersionUID = 1L;

        WrappedException(Throwable cause) {
            super(cause);
        }
    }
}
