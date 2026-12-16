package kbe.tcmcp;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * UIDs of objects created through this server (tc_create_item, CREATED lines of tc_run_program).
 * tc_delete_objects deletes only these, so tests can clean up but never touch production data.
 * Kept in WORKDIR/tracked_uids.txt so a restart does not lose them.
 */
public final class Tracked {
    private final Path file;
    private final Set<String> uids = new LinkedHashSet<>();

    public Tracked(Path workdir) throws IOException {
        file = workdir.resolve("tracked_uids.txt");
        if (Files.exists(file)) {
            for (String l : Files.readAllLines(file, StandardCharsets.UTF_8)) if (!l.trim().isEmpty()) uids.add(l.trim());
        }
    }

    public synchronized void add(String uid) throws IOException {
        if (uids.add(uid)) save();
    }

    public synchronized void remove(List<String> gone) throws IOException {
        if (uids.removeAll(gone)) save();
    }

    public synchronized boolean contains(String uid) {
        return uids.contains(uid);
    }

    public synchronized List<String> all() {
        return new ArrayList<>(uids);
    }

    private void save() throws IOException {
        Files.write(file, uids, StandardCharsets.UTF_8);
    }
}
