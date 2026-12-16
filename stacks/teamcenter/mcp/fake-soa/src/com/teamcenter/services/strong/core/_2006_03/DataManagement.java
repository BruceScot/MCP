package com.teamcenter.services.strong.core._2006_03;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import com.teamcenter.soa.client.model.strong.Item;
import com.teamcenter.soa.client.model.strong.ItemRevision;

/** Fake SOA: DataManagement data types (release 2006_03). */
public class DataManagement {
    public static class ItemProperties {
        public String clientId = "";
        public String itemId = "";
        public String revId = "";
        public String name = "";
        public String type = "";
        public String description = "";
        public String uom = "";
    }

    public static class CreateItemsOutput {
        public String clientId;
        public Item item;
        public ItemRevision itemRev;
        public ModelObject[] datasets = new ModelObject[0];
    }

    public static class CreateItemsResponse {
        public CreateItemsOutput[] output;
        public ServiceData serviceData;
    }
}
