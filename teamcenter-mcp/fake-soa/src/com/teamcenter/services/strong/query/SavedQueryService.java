package com.teamcenter.services.strong.query;

import com.teamcenter.services.strong.query._2006_03.SavedQuery;
import com.teamcenter.soa.client.Connection;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.strong.ImanQuery;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;
import kbe.fakesoa.FakeServiceData;
import kbe.fakesoa.FakeStore;

/** Fake SOA: saved queries. Entries map to properties; values support the * and ? wildcards. */
public class SavedQueryService {
    private final Connection conn;

    private SavedQueryService(Connection conn) {
        this.conn = conn;
    }

    public static SavedQueryService getService(Connection conn) {
        return new SavedQueryService(conn);
    }

    public SavedQuery.GetSavedQueriesResponse getSavedQueries() {
        conn.requireLogin();
        FakeStore st = FakeStore.get().read();
        List<SavedQuery.SavedQueryObject> out = new ArrayList<>();
        for (String u : st.uids("ImanQuery")) {
            SavedQuery.SavedQueryObject o = new SavedQuery.SavedQueryObject();
            o.query = (ImanQuery) conn.object(u);
            o.name = st.prop(u, "query_name");
            o.description = "Simulator query, entries: " + st.prop(u, "entries");
            out.add(o);
        }
        SavedQuery.GetSavedQueriesResponse r = new SavedQuery.GetSavedQueriesResponse();
        r.queries = out.toArray(new SavedQuery.SavedQueryObject[0]);
        r.serviceData = new FakeServiceData();
        return r;
    }

    public com.teamcenter.services.strong.query._2007_06.SavedQuery.ExecuteSavedQueriesResponse executeSavedQueries(
            com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput[] inputs) {
        conn.requireLogin();
        FakeStore st = FakeStore.get().read();
        FakeServiceData sd = new FakeServiceData();
        List<com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults> results = new ArrayList<>();
        for (com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryInput in : inputs) {
            com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults res =
                new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults();
            List<String> hits = new ArrayList<>();
            String q = in.query == null ? null : in.query.getUid();
            if (q == null || !"ImanQuery".equals(st.type(q))) {
                sd.error("Invalid saved query.");
            } else {
                Map<String, String> map = new LinkedHashMap<>();
                for (String e : FakeStore.split(st.prop(q, "entries"))) {
                    String[] kv = e.split("=", 2);
                    map.put(kv[0].trim(), kv[1].trim());
                }
                String target = map.containsKey("Revision") ? "ItemRevision" : "Item";
                boolean bad = false;
                for (String e : in.entries) {
                    if (!map.containsKey(e)) {
                        sd.error("The query entry \"" + e + "\" is not valid for query " + st.prop(q, "query_name")
                            + "; valid entries: " + map.keySet());
                        bad = true;
                    }
                }
                if (!bad) {
                    for (String u : st.uids(target)) {
                        boolean ok = true;
                        for (int i = 0; i < in.entries.length && ok; i++) {
                            String v = st.prop(u, map.get(in.entries[i]));
                            ok = v != null && wildcard(in.values[i]).matcher(v).matches();
                        }
                        if (ok) hits.add(u);
                        if (in.maxNumToReturn > 0 && hits.size() >= in.maxNumToReturn) break;
                    }
                }
            }
            res.numOfObjects = hits.size();
            res.objectUIDS = hits.toArray(new String[0]);
            res.objects = new ModelObject[hits.size()];
            for (int i = 0; i < hits.size(); i++) res.objects[i] = conn.object(hits.get(i));
            results.add(res);
        }
        com.teamcenter.services.strong.query._2007_06.SavedQuery.ExecuteSavedQueriesResponse r =
            new com.teamcenter.services.strong.query._2007_06.SavedQuery.ExecuteSavedQueriesResponse();
        r.arrayOfResults = results.toArray(new com.teamcenter.services.strong.query._2007_06.SavedQuery.SavedQueryResults[0]);
        r.serviceData = sd;
        return r;
    }

    private static Pattern wildcard(String v) {
        StringBuilder b = new StringBuilder();
        for (char c : String.valueOf(v).toCharArray()) {
            if (c == '*') b.append(".*");
            else if (c == '?') b.append('.');
            else b.append(Pattern.quote(String.valueOf(c)));
        }
        return Pattern.compile(b.toString(), Pattern.CASE_INSENSITIVE);
    }
}
