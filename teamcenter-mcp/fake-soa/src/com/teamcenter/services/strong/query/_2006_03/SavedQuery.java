package com.teamcenter.services.strong.query._2006_03;

import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.ImanQuery;

/** Fake SOA: SavedQuery data types (release 2006_03). */
public class SavedQuery {
    public static class SavedQueryObject {
        public ImanQuery query;
        public String name;
        public String description;
    }

    public static class GetSavedQueriesResponse {
        public SavedQueryObject[] queries;
        public ServiceData serviceData;
    }
}
