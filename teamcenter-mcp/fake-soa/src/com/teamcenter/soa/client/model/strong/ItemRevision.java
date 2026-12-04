package com.teamcenter.soa.client.model.strong;

import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: strong type ItemRevision. */
public interface ItemRevision extends WorkspaceObject {
    String get_item_revision_id() throws NotLoadedException;

    Item get_items_tag() throws NotLoadedException;
}
