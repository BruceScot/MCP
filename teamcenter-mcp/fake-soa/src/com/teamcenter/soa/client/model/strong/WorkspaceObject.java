package com.teamcenter.soa.client.model.strong;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: strong type WorkspaceObject. */
public interface WorkspaceObject extends ModelObject {
    String get_object_name() throws NotLoadedException;

    String get_object_desc() throws NotLoadedException;

    String get_object_type() throws NotLoadedException;
}
