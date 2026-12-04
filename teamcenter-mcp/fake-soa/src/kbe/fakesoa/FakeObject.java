package kbe.fakesoa;

import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.Property;
import com.teamcenter.soa.client.model.Type;
import com.teamcenter.soa.client.model.strong.Folder;
import com.teamcenter.soa.client.model.strong.ImanQuery;
import com.teamcenter.soa.client.model.strong.Item;
import com.teamcenter.soa.client.model.strong.ItemRevision;
import com.teamcenter.soa.client.model.strong.User;
import com.teamcenter.soa.exceptions.NotLoadedException;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * A simulated business object. Like the real client, a property can only be read after it was loaded with
 * DataManagementService.getProperties (or came back loaded from a service); otherwise NotLoadedException.
 */
public class FakeObject implements ModelObject {
    protected final Connection conn;
    private final String uid;
    private final String type;
    private final Map<String, String> loaded = new HashMap<>();

    FakeObject(Connection conn, String uid, String type) {
        this.conn = conn;
        this.uid = uid;
        this.type = type == null ? "POM_object" : type;
    }

    public static FakeObject create(Connection conn, String uid, String type) {
        if ("Item".equals(type)) return new FakeItem(conn, uid, type);
        if ("ItemRevision".equals(type)) return new FakeRevision(conn, uid, type);
        if ("Folder".equals(type)) return new FakeFolder(conn, uid, type);
        if ("User".equals(type)) return new FakeUser(conn, uid, type);
        if ("ImanQuery".equals(type)) return new FakeQuery(conn, uid, type);
        return new FakeObject(conn, uid, type);
    }

    /** Load properties from the store; returns the names that do not exist on this object. */
    public java.util.List<String> load(String[] names) {
        FakeStore st = FakeStore.get().read();
        java.util.List<String> missing = new java.util.ArrayList<>();
        Map<String, String> all = st.props(uid);
        for (String n : names) {
            if (n.equals("object_string")) {
                loaded.put(n, objectString(all));
            } else if (n.equals("object_type") && !all.containsKey(n)) {
                loaded.put(n, type);
            } else if (all.containsKey(n) && !n.equals("password")) {
                loaded.put(n, all.get(n));
            } else if (n.equals("release_status_list") || n.equals("object_desc")) {
                loaded.put(n, "");
            } else {
                missing.add(n);
            }
        }
        return missing;
    }

    private String objectString(Map<String, String> all) {
        String id = all.getOrDefault("item_id", "");
        String name = all.getOrDefault("object_name", all.getOrDefault("query_name", all.getOrDefault("user_id", uid)));
        if ("Item".equals(type)) return id + "-" + name;
        if ("ItemRevision".equals(type)) return id + "/" + all.getOrDefault("item_revision_id", "") + ";1-" + name;
        return name;
    }

    @Override
    public String getUid() {
        return uid;
    }

    @Override
    public Type getTypeObject() {
        return new Type(type);
    }

    @Override
    public Property getPropertyObject(String name) throws NotLoadedException {
        return new Property(name, getPropertyDisplayableValue(name));
    }

    @Override
    public String getPropertyDisplayableValue(String name) throws NotLoadedException {
        if (!loaded.containsKey(name)) {
            throw new NotLoadedException("Property " + name + " of " + uid + " is not loaded (call getProperties first)");
        }
        return loaded.get(name);
    }

    protected ModelObject[] refs(String name) throws NotLoadedException {
        List<String> uids = FakeStore.split(getPropertyDisplayableValue(name));
        ModelObject[] out = new ModelObject[uids.size()];
        for (int i = 0; i < out.length; i++) out[i] = conn.object(uids.get(i));
        return out;
    }

    public String get_object_name() throws NotLoadedException {
        return getPropertyDisplayableValue("object_name");
    }

    public String get_object_desc() throws NotLoadedException {
        return getPropertyDisplayableValue("object_desc");
    }

    public String get_object_type() throws NotLoadedException {
        return getPropertyDisplayableValue("object_type");
    }

    @Override
    public String toString() {
        return type + "(" + uid + ")";
    }

    static final class FakeItem extends FakeObject implements Item {
        FakeItem(Connection c, String u, String t) {
            super(c, u, t);
        }

        public String get_item_id() throws NotLoadedException {
            return getPropertyDisplayableValue("item_id");
        }

        public ModelObject[] get_revision_list() throws NotLoadedException {
            return refs("revision_list");
        }
    }

    static final class FakeRevision extends FakeObject implements ItemRevision {
        FakeRevision(Connection c, String u, String t) {
            super(c, u, t);
        }

        public String get_item_revision_id() throws NotLoadedException {
            return getPropertyDisplayableValue("item_revision_id");
        }

        public Item get_items_tag() throws NotLoadedException {
            ModelObject[] r = refs("items_tag");
            return r.length == 0 ? null : (Item) r[0];
        }
    }

    static final class FakeFolder extends FakeObject implements Folder {
        FakeFolder(Connection c, String u, String t) {
            super(c, u, t);
        }

        public ModelObject[] get_contents() throws NotLoadedException {
            return refs("contents");
        }
    }

    static final class FakeUser extends FakeObject implements User {
        FakeUser(Connection c, String u, String t) {
            super(c, u, t);
        }

        public String get_user_id() throws NotLoadedException {
            return getPropertyDisplayableValue("user_id");
        }

        public Folder get_home_folder() throws NotLoadedException {
            ModelObject[] r = refs("home_folder");
            return r.length == 0 ? null : (Folder) r[0];
        }
    }

    static final class FakeQuery extends FakeObject implements ImanQuery {
        FakeQuery(Connection c, String u, String t) {
            super(c, u, t);
        }
    }
}
