package com.teamcenter.soa.client.model;

public class ErrorStack {
    private final String[] messages;

    public ErrorStack(String... messages) {
        this.messages = messages;
    }

    public String[] getMessages() {
        return messages;
    }

    public ErrorValue[] getErrorValues() {
        ErrorValue[] v = new ErrorValue[messages.length];
        for (int i = 0; i < messages.length; i++) v[i] = new ErrorValue(515001, messages[i]);
        return v;
    }
}
