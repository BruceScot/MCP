package kbe.fakesoa;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.TreeSet;

/**
 * The simulated Teamcenter database: a properties file shared by teamcenter-mcp and the programs it runs
 * (path: system property kbe.fake.tc.store, else KBE_FAKE_TC_STORE, else ./fake_tc_store.properties).
 *
 * <pre>
 * obj.UID.type = Item | ItemRevision | Folder | User | ImanQuery
 * obj.UID.p.NAME = value              (references: comma-separated UIDs)
 * </pre>
 * Every operation re-reads the file, so changes by another process are seen. Not for concurrent writers.
 */
public final class FakeStore {
    public static final String[] REFERENCE_PROPS = {"items_tag", "revision_list", "contents", "home_folder", "owning_user"};
    private static FakeStore instance;
    private final Path path;
    private Properties p = new Properties();

    private FakeStore(Path path) {
        this.path = path;
    }

    public static synchronized FakeStore get() {
        String loc = System.getProperty("kbe.fake.tc.store");
        if (loc == null || loc.isEmpty()) loc = System.getenv("KBE_FAKE_TC_STORE");
        if (loc == null || loc.isEmpty()) loc = "fake_tc_store.properties";
        Path path = Paths.get(loc).toAbsolutePath();
        if (instance == null || !instance.path.equals(path)) instance = new FakeStore(path);
        return instance;
    }

    public Path path() {
        return path;
    }

    private void load() {
        p = new Properties();
        if (!Files.exists(path)) {
            seed();
            save();
            return;
        }
        try (InputStream in = Files.newInputStream(path)) {
            p.load(new java.io.InputStreamReader(in, StandardCharsets.UTF_8));
        } catch (IOException ex) {
            throw new IllegalStateException("cannot read simulator store " + path + ": " + ex, ex);
        }
    }

    private void save() {
        try {
            if (path.getParent() != null) Files.createDirectories(path.getParent());
            Path tmp = path.resolveSibling(path.getFileName() + ".tmp");
            try (OutputStream out = Files.newOutputStream(tmp)) {
                java.io.Writer w = new java.io.OutputStreamWriter(out, StandardCharsets.UTF_8);
                p.store(w, "KBE Teamcenter simulator");
                w.flush();
            }
            Files.move(tmp, path, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (IOException ex) {
            throw new IllegalStateException("cannot write simulator store " + path + ": " + ex, ex);
        }
    }

    /** Run a change with an exclusive file lock (teamcenter-mcp and a test program may both write). */
    public synchronized <T> T write(java.util.function.Supplier<T> change) {
        Path lock = path.resolveSibling(path.getFileName() + ".lock");
        try {
            if (lock.getParent() != null) Files.createDirectories(lock.getParent());
            try (FileChannel ch = FileChannel.open(lock, StandardOpenOption.CREATE, StandardOpenOption.WRITE);
                 FileLock ignored = ch.lock()) {
                load();
                T out = change.get();
                save();
                return out;
            }
        } catch (IOException ex) {
            throw new IllegalStateException("cannot lock simulator store: " + ex, ex);
        }
    }

    public synchronized FakeStore read() {
        load();
        return this;
    }

    // ------------------------------------------------------------------ data access (call read() / write() first)

    public boolean exists(String uid) {
        return p.containsKey("obj." + uid + ".type");
    }

    public String type(String uid) {
        return p.getProperty("obj." + uid + ".type");
    }

    public String prop(String uid, String name) {
        return p.getProperty("obj." + uid + ".p." + name);
    }

    public Map<String, String> props(String uid) {
        Map<String, String> m = new LinkedHashMap<>();
        String pre = "obj." + uid + ".p.";
        for (String k : new TreeSet<>(p.stringPropertyNames())) if (k.startsWith(pre)) m.put(k.substring(pre.length()), p.getProperty(k));
        return m;
    }

    public void set(String uid, String name, String value) {
        if (value == null) p.remove("obj." + uid + ".p." + name);
        else p.setProperty("obj." + uid + ".p." + name, value);
    }

    public String create(String type) {
        int n = Integer.parseInt(p.getProperty("seq", "1000")) + 1;
        p.setProperty("seq", String.valueOf(n));
        String uid = "fake" + Integer.toString(n, 36) + type.charAt(0);
        p.setProperty("obj." + uid + ".type", type);
        return uid;
    }

    public void delete(String uid) {
        String pre = "obj." + uid + ".";
        for (String k : new ArrayList<>(p.stringPropertyNames())) if (k.startsWith(pre)) p.remove(k);
        for (String k : new ArrayList<>(p.stringPropertyNames())) { // drop dangling references
            if (!k.endsWith(".p.contents") && !k.endsWith(".p.revision_list")) continue;
            List<String> refs = new ArrayList<>(split(p.getProperty(k)));
            if (refs.remove(uid)) p.setProperty(k, String.join(",", refs));
        }
    }

    public List<String> uids(String type) {
        List<String> out = new ArrayList<>();
        for (String k : new TreeSet<>(p.stringPropertyNames())) {
            if (k.startsWith("obj.") && k.endsWith(".type") && (type == null || type.equals(p.getProperty(k)))) {
                out.add(k.substring(4, k.length() - 5));
            }
        }
        return out;
    }

    public String userUid(String userId) {
        for (String u : uids("User")) if (userId.equals(prop(u, "user_id"))) return u;
        return null;
    }

    public static List<String> split(String refs) {
        List<String> out = new ArrayList<>();
        if (refs == null || refs.isEmpty()) return out;
        for (String s : refs.split(",")) if (!s.trim().isEmpty()) out.add(s.trim());
        return out;
    }

    public static boolean isReference(String name) {
        for (String r : REFERENCE_PROPS) if (r.equals(name)) return true;
        return false;
    }

    /** A new Item with revision A in the user's home folder. Returns {item uid, revision uid}. */
    public String[] createItem(String itemId, String name, String type, String desc, String revId, String owner, String folder) {
        String item = create("Item");
        String rev = create("ItemRevision");
        set(item, "item_id", itemId);
        set(item, "object_name", name);
        set(item, "object_type", type == null || type.isEmpty() ? "Item" : type);
        set(item, "object_desc", desc == null ? "" : desc);
        set(item, "revision_list", rev);
        set(item, "owning_user", owner);
        set(rev, "item_id", itemId);
        set(rev, "item_revision_id", revId == null || revId.isEmpty() ? "A" : revId);
        set(rev, "object_name", name);
        set(rev, "object_type", (type == null || type.isEmpty() ? "Item" : type) + "Revision");
        set(rev, "object_desc", desc == null ? "" : desc);
        set(rev, "items_tag", item);
        set(rev, "owning_user", owner);
        if (folder != null) {
            List<String> c = new ArrayList<>(split(prop(folder, "contents")));
            c.add(item);
            set(folder, "contents", String.join(",", c));
        }
        return new String[] {item, rev};
    }

    public String nextItemId() {
        int max = 0;
        for (String u : uids("Item")) {
            try {
                max = Math.max(max, Integer.parseInt(prop(u, "item_id")));
            } catch (NumberFormatException ignored) {
                // not numeric
            }
        }
        return String.format("%06d", max + 1);
    }

    private void seed() {
        String user = create("User");
        String home = create("Folder");
        set(user, "user_id", "kbe");
        set(user, "user_name", "KBE Test");
        set(user, "password", "kbe");
        set(user, "home_folder", home);
        set(home, "object_name", "Home");
        set(home, "object_type", "Folder");
        set(home, "owning_user", user);
        query("Item ID", "Item ID=item_id,Name=object_name,Type=object_type");
        query("Item Name", "Name=object_name");
        query("Item Revision...", "Item ID=item_id,Revision=item_revision_id,Name=object_name");
        createItem("000001", "Bracket", "Item", "Sample bracket", "A", user, home);
        createItem("000002", "Housing", "Item", "Sample housing", "A", user, home);
        String rel = createItem("000003", "Released part", "Item", "Released, cannot be deleted", "A", user, home)[1];
        set(rel, "release_status_list", "TCM Released");
    }

    private void query(String name, String entries) {
        String q = create("ImanQuery");
        set(q, "query_name", name);
        set(q, "entries", entries);
    }

    public static List<String> sorted(java.util.Collection<String> c) {
        List<String> l = new ArrayList<>(c);
        Collections.sort(l);
        return l;
    }
}
