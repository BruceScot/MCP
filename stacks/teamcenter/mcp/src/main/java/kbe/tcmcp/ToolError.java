package kbe.tcmcp;

/** An error the model should read (bad input, object not found, Teamcenter refused): reported as a tool error. */
public class ToolError extends Exception {
    public ToolError(String message) {
        super(message);
    }

    public ToolError(String message, Throwable cause) {
        super(message, cause);
    }
}
