package kbe.tcmcp;

/** Short, readable text for exceptions (the cause chain, without stack traces). */
public final class Errors {
    private Errors() {
    }

    public static String describe(Throwable t) {
        StringBuilder b = new StringBuilder();
        Throwable cur = t;
        int depth = 0;
        while (cur != null && depth < 4) {
            if (depth > 0) b.append(" <- ");
            String m = cur.getMessage();
            b.append(cur.getClass().getSimpleName()).append(m == null ? "" : ": " + m);
            cur = cur.getCause() == cur ? null : cur.getCause();
            depth++;
        }
        return b.toString();
    }
}
