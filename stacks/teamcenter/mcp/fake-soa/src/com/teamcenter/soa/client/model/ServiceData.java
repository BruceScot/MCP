package com.teamcenter.soa.client.model;

public interface ServiceData {
    int sizeOfPlainObjects();

    ModelObject getPlainObject(int index);

    int sizeOfCreatedObjects();

    ModelObject getCreatedObject(int index);

    int sizeOfDeletedObjects();

    String getDeletedObject(int index);

    int sizeOfPartialErrors();

    ErrorStack getPartialError(int index);
}
