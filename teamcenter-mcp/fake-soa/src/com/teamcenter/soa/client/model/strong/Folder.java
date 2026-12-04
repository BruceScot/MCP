package com.teamcenter.soa.client.model.strong;

import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: strong type Folder. */
public interface Folder extends WorkspaceObject {
    ModelObject[] get_contents() throws NotLoadedException;
}
