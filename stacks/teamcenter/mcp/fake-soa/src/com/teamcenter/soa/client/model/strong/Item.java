package com.teamcenter.soa.client.model.strong;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: strong type Item. */
public interface Item extends WorkspaceObject {
    String get_item_id() throws NotLoadedException;

    ModelObject[] get_revision_list() throws NotLoadedException;
}
