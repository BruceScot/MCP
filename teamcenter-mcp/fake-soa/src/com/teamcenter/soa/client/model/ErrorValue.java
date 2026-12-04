package com.teamcenter.soa.client.model;

public class ErrorValue {
    private final int code;
    private final String message;

    public ErrorValue(int code, String message) {
        this.code = code;
        this.message = message;
    }

    public int getCode() {
        return code;
    }

    public String getMessage() {
        return message;
    }
}
