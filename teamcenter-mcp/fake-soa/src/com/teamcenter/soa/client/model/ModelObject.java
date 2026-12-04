package com.teamcenter.soa.client.model;

import com.teamcenter.soa.exceptions.NotLoadedException;

/** Fake SOA: a business object. Properties must be loaded (DataManagementService.getProperties) before reading. */
public interface ModelObject {
    String getUid();

    Type getTypeObject();

    Property getPropertyObject(String name) throws NotLoadedException;

    String getPropertyDisplayableValue(String name) throws NotLoadedException;
}
