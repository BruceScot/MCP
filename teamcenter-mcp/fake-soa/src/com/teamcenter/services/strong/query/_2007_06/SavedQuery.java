package com.teamcenter.services.strong.query._2007_06;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.ImanQuery;

/** Fake SOA: SavedQuery data types (release 2007_06). */
public class SavedQuery {
    public static class SavedQueryInput {
        public String clientId = "";
        public ImanQuery query;
        public String[] entries = new String[0];
        public String[] values = new String[0];
        public int maxNumToReturn;
        public int resultsType;
        public ModelObject[] limitList = new ModelObject[0];
        public int limitListCount;
    }

    public static class SavedQueryResults {
        public int numOfObjects;
        public String[] objectUIDS;
        public ModelObject[] objects;
    }

    public static class ExecuteSavedQueriesResponse {
        public SavedQueryResults[] arrayOfResults;
        public ServiceData serviceData;
    }
}
