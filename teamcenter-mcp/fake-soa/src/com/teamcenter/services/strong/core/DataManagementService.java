package com.teamcenter.services.strong.core;

import com.teamcenter.services.strong.core._2006_03.DataManagement;
import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.Item;
import com.teamcenter.soa.client.model.strong.ItemRevision;
import java.util.ArrayList;
import java.util.List;
import kbe.fakesoa.FakeObject;
import kbe.fakesoa.FakeServiceData;
import kbe.fakesoa.FakeStore;

/** Fake SOA: DataManagementService (the subset the platform uses). */
public class DataManagementService {
    private final Connection conn;

    private DataManagementService(Connection conn) {
        this.conn = conn;
    }

    public static DataManagementService getService(Connection conn) {
        return new DataManagementService(conn);
    }

    public ServiceData getProperties(ModelObject[] objects, String[] attributes) {
        conn.requireLogin();
        FakeServiceData sd = new FakeServiceData();
        FakeStore st = FakeStore.get().read();
        for (ModelObject o : objects) {
            if (o == null) continue;
            if (!st.exists(o.getUid())) {
                sd.error("Object " + o.getUid() + " does not exist (deleted?).");
                continue;
            }
            for (String m : ((FakeObject) o).load(attributes)) {
                sd.error("The property " + m + " does not exist on type " + o.getTypeObject().getName() + ".");
            }
            sd.plain.add(o);
        }
        return sd;
    }

    public ServiceData loadObjects(String[] uids) {
        conn.requireLogin();
        FakeServiceData sd = new FakeServiceData();
        FakeStore st = FakeStore.get().read();
        for (String u : uids) {
            if (st.exists(u)) sd.plain.add(conn.object(u));
            else sd.error("The object " + u + " could not be loaded: invalid UID.");
        }
        return sd;
    }

    public DataManagement.CreateItemsResponse createItems(DataManagement.ItemProperties[] props, ModelObject container,
                                                          String relationType) {
        conn.requireLogin();
        FakeServiceData sd = new FakeServiceData();
        List<DataManagement.CreateItemsOutput> out = new ArrayList<>();
        FakeStore.get().write(() -> {
            FakeStore st = FakeStore.get();
            String folder = container != null ? container.getUid() : st.prop(conn.loggedInUser(), "home_folder");
            for (DataManagement.ItemProperties p : props) {
                String id = p.itemId == null || p.itemId.isEmpty() ? st.nextItemId() : p.itemId;
                boolean dup = false;
                for (String u : st.uids("Item")) dup |= id.equals(st.prop(u, "item_id"));
                if (dup) {
                    sd.error("The item ID " + id + " already exists.");
                    continue;
                }
                if (p.name == null || p.name.isEmpty()) {
                    sd.error("The object name is required.");
                    continue;
                }
                String[] made = st.createItem(id, p.name, p.type, p.description, p.revId, conn.loggedInUser(), folder);
                DataManagement.CreateItemsOutput o = new DataManagement.CreateItemsOutput();
                o.clientId = p.clientId;
                o.item = (Item) conn.object(made[0]);
                o.itemRev = (ItemRevision) conn.object(made[1]);
                sd.created.add(o.item);
                sd.created.add(o.itemRev);
                out.add(o);
            }
            return null;
        });
        DataManagement.CreateItemsResponse r = new DataManagement.CreateItemsResponse();
        r.output = out.toArray(new DataManagement.CreateItemsOutput[0]);
        r.serviceData = sd;
        return r;
    }

    /** Deletes the objects; an Item takes its revisions with it. Released objects are refused, as on a real server. */
    public ServiceData deleteObjects(ModelObject[] objects) {
        conn.requireLogin();
        FakeServiceData sd = new FakeServiceData();
        FakeStore.get().write(() -> {
            FakeStore st = FakeStore.get();
            for (ModelObject o : objects) {
                String uid = o.getUid();
                if (!st.exists(uid)) {
                    sd.error("Object " + uid + " does not exist.");
                    continue;
                }
                List<String> all = new ArrayList<>();
                all.add(uid);
                all.addAll(FakeStore.split(st.prop(uid, "revision_list")));
                String released = null;
                for (String u : all) {
                    String s = st.prop(u, "release_status_list");
                    if (s != null && !s.isEmpty()) released = u;
                }
                if (released != null) {
                    sd.error("Object " + uid + " cannot be deleted: " + released + " has a release status.");
                    continue;
                }
                for (String u : all) {
                    st.delete(u);
                    sd.deleted.add(u);
                }
            }
            return null;
        });
        return sd;
    }
}
