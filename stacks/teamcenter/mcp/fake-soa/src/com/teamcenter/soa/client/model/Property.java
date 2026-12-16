package com.teamcenter.soa.client.model;

public class Property {
    private final String name;
    private final String value;

    public Property(String name, String value) {
        this.name = name;
        this.value = value;
    }

    public String getName() {
        return name;
    }

    public String getStringValue() {
        return value;
    }

    public String getDisplayableValue() {
        return value;
    }
}
