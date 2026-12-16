package kbe.tcmcp;

import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidCredentialsException;
import com.teamcenter.schemas.soa._2006_03.exceptions.InvalidUserException;
import com.teamcenter.services.strong.core.DataManagementService;
import com.teamcenter.services.strong.core.SessionService;
import com.teamcenter.services.strong.core._2006_03.DataManagement;
import com.teamcenter.services.strong.core._2006_03.Session;
import com.teamcenter.services.strong.query.SavedQueryService;
import com.teamcenter.services.strong.query._2006_03.SavedQuery;
import com.teamcenter.soa.SoaConstants;
import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.CredentialManager;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.ImanQuery;
import com.teamcenter.soa.exceptions.CanceledOperationException;
import com.teamcenter.soa.exceptions.NotLoadedException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Every Teamcenter SOA call of teamcenter-mcp is in this file, so it is the one place to adjust when the
 * real 2412 client libraries differ from what the simulator (fake-soa) assumes. See docs/TEAMCENTER_M0.md.
 */
public final class SoaBackend {
    public static final String[] DEFAULT_PROPS = {"object_string", "object_type", "object_name"};
    private final Config cfg;
    private Connection conn;
    private String userUid;
    private String userId;

    public SoaBackend(Config cfg) {
        this.cfg = cfg;
    }

    // ------------------------------------------------------------------ session

    private final class Credentials implements CredentialManager {
        public int getCredentialType() {
            return SoaConstants.CLIENT_CREDENTIAL_TYPE_STD;
        }

        public String[] getCredentials(InvalidCredentialsException e) throws CanceledOperationException {
            throw new CanceledOperationException("credentials rejected: " + e.getMessage());
        }

        public String[] getCredentials(InvalidUserException e) throws CanceledOperationException {
            // session expired: log in again with the configured account (no prompting on a node)
            return new String[] {cfg.user, cfg.password(), cfg.group, cfg.role, cfg.discriminator};
        }

        public void setGroupRole(String group, String role) {
        }

        public void setUserPassword(String user, String password, String discriminator) {
        }
    }

    public synchronized Connection connection() throws ToolError {
        if (conn != null) return conn;
        if (cfg.user.isEmpty() || cfg.password().isEmpty()) {
            throw new ToolError("Teamcenter account not configured on this node: set TC_MCP_USER and TC_MCP_PASSWORD_FILE");
        }
        Connection c = new Connection(cfg.host, new Credentials(), SoaConstants.REST, SoaConstants.HTTP);
        try {
            Session.LoginResponse r = SessionService.getService(c).login(
                cfg.user, cfg.password(), cfg.group, cfg.role, cfg.locale, cfg.discriminator);
            userUid = r.user.getUid();
        } catch (InvalidCredentialsException ex) {
            throw new ToolError("Teamcenter login failed for " + cfg.user + " at " + cfg.host + ": " + ex.getMessage(), ex);
        } catch (RuntimeException ex) {
            throw new ToolError("cannot reach Teamcenter at " + cfg.host + ": " + Errors.describe(ex), ex);
        }
        conn = c;
        userId = cfg.user;
        Log.info("logged in to " + cfg.host + " as " + cfg.user);
        return conn;
    }

    public synchronized void logout() {
        if (conn == null) return;
        try {
            SessionService.getService(conn).logout();
        } catch (Exception ex) {
            Log.info("logout: " + Errors.describe(ex));
        }
        conn = null;
    }

    public Map<String, Object> status() throws ToolError {
        connection();
        return Json.map("logged_in", true, "user", userId, "user_uid", userUid);
    }

    // ------------------------------------------------------------------ helpers

    /** Partial errors as text; empty when the call fully succeeded. */
    static List<String> errors(ServiceData sd) {
        List<String> out = new ArrayList<>();
        if (sd == null) return out;
        for (int i = 0; i < sd.sizeOfPartialErrors(); i++) {
            out.add(String.join(" / ", sd.getPartialError(i).getMessages()));
        }
        return out;
    }

    private ModelObject[] load(List<String> uids) throws ToolError {
        ServiceData sd = DataManagementService.getService(connection()).loadObjects(uids.toArray(new String[0]));
        List<String> err = errors(sd);
        if (!err.isEmpty() && sd.sizeOfPlainObjects() == 0) throw new ToolError(String.join("; ", err));
        ModelObject[] out = new ModelObject[sd.sizeOfPlainObjects()];
        for (int i = 0; i < out.length; i++) out[i] = sd.getPlainObject(i);
        return out;
    }

    /** Loads the properties and renders each object as {uid, type, props}; unknown property names are reported. */
    private Map<String, Object> render(ModelObject[] objs, List<String> props) throws ToolError {
        String[] names = (props == null || props.isEmpty() ? List.of(DEFAULT_PROPS) : props).toArray(new String[0]);
        List<Object> rows = new ArrayList<>();
        List<String> warnings = new ArrayList<>();
        if (objs.length > 0) {
            ServiceData sd = DataManagementService.getService(connection()).getProperties(objs, names);
            warnings.addAll(errors(sd));
        }
        for (ModelObject o : objs) {
            Map<String, Object> values = new LinkedHashMap<>();
            for (String n : names) {
                try {
                    values.put(n, o.getPropertyDisplayableValue(n));
                } catch (NotLoadedException ex) {
                    values.put(n, null);
                }
            }
            rows.add(Json.map("uid", o.getUid(), "type", o.getTypeObject().getName(), "props", values));
        }
        Map<String, Object> out = Json.map("count", rows.size(), "objects", rows);
        if (!warnings.isEmpty()) out.put("warnings", warnings);
        return out;
    }

    // ------------------------------------------------------------------ operations

    public Map<String, Object> listQueries() throws ToolError {
        SavedQuery.GetSavedQueriesResponse r = SavedQueryService.getService(connection()).getSavedQueries();
        List<Object> rows = new ArrayList<>();
        for (SavedQuery.SavedQueryObject q : r.queries) rows.add(Json.map("name", q.name, "description", q.description));
        return Json.map("count", rows.size(), "queries", rows);
    }

    private ImanQuery findQuery(String name) throws ToolError {
        SavedQuery.GetSavedQueriesResponse r = SavedQueryService.getService(connection()).getSavedQueries();
        List<String> names = new ArrayList<>();
        for (SavedQuery.SavedQueryObject q : r.queries) {
            if (name.equals(q.name)) return q.query;
            names.add(q.name);
        }
        throw new ToolError("saved query '" + name + "' not found; call tc_list_queries (" + names.size() + " queries)");
    }

    public Map<String, Object> query(String name, Map<String, String> entries, int max, List<String> props) throws ToolError {
        com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput in =
            new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput();
        in.query = findQuery(name);
        in.entries = entries.keySet().toArray(new String[0]);
        in.values = entries.values().toArray(new String[0]);
        in.maxNumToReturn = max;
        com.teamcenter.services.strong.query._2007_06.SavedQuery.ExecuteSavedQueriesResponse r =
            SavedQueryService.getService(connection()).executeSavedQueries(
                new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput[] {in});
        List<String> err = errors(r.serviceData);
        if (!err.isEmpty() && (r.arrayOfResults.length == 0 || r.arrayOfResults[0].numOfObjects == 0)) {
            throw new ToolError("query '" + name + "' failed: " + String.join("; ", err));
        }
        com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults res = r.arrayOfResults[0];
        ModelObject[] objs = res.objects;
        if (objs == null || objs.length < res.numOfObjects) objs = load(List.of(res.objectUIDS)); // some servers return UIDs only
        Map<String, Object> out = render(objs, props);
        out.put("query", name);
        return out;
    }

    public Map<String, Object> findItem(String itemId, List<String> props) throws ToolError {
        Map<String, String> e = new LinkedHashMap<>();
        e.put(cfg.itemQueryEntry, itemId);
        return query(cfg.itemQuery, e, 20, props);
    }

    public Map<String, Object> properties(List<String> uids, List<String> props) throws ToolError {
        if (uids.isEmpty()) throw new ToolError("uids is empty");
        return render(load(uids), props);
    }

    /** Creates an Item (with its first revision); returns their UIDs. */
    public Map<String, Object> createItem(String itemId, String name, String type, String desc) throws ToolError {
        DataManagement.ItemProperties p = new DataManagement.ItemProperties();
        p.clientId = "kbe";
        p.itemId = itemId == null ? "" : itemId;
        p.revId = "";
        p.name = name;
        p.type = type;
        p.description = desc == null ? "" : desc;
        ModelObject folder = null;
        if (!cfg.testFolderUid.isEmpty()) folder = load(List.of(cfg.testFolderUid))[0];
        DataManagement.CreateItemsResponse r = DataManagementService.getService(connection())
            .createItems(new DataManagement.ItemProperties[] {p}, folder, "contents");
        List<String> err = errors(r.serviceData);
        if (r.output == null || r.output.length == 0) {
            throw new ToolError("create item failed: " + (err.isEmpty() ? "no output" : String.join("; ", err)));
        }
        Map<String, Object> out = render(new ModelObject[] {r.output[0].item, r.output[0].itemRev},
            List.of("object_string", "item_id", "object_name", "object_type"));
        out.put("item_uid", r.output[0].item.getUid());
        out.put("revision_uid", r.output[0].itemRev.getUid());
        return out;
    }

    public Map<String, Object> delete(List<String> uids) throws ToolError {
        ModelObject[] objs = load(uids);
        ServiceData sd = DataManagementService.getService(connection()).deleteObjects(objs);
        List<String> deleted = new ArrayList<>();
        for (int i = 0; i < sd.sizeOfDeletedObjects(); i++) deleted.add(sd.getDeletedObject(i));
        Map<String, Object> out = Json.map("deleted", deleted);
        List<String> err = errors(sd);
        if (!err.isEmpty()) out.put("errors", err);
        return out;
    }
}
