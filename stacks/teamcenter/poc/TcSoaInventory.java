// Teamcenter SOA Java client inventory (M0 probe, see kbe-platform/docs/TEAMCENTER_M0.md).
//
// Loads every jar of the SOA client kit and writes the public API (classes, methods, fields, enum values) to JSON.
// Needs neither the Teamcenter jars at compile time nor a Teamcenter server:
//
//   javac TcSoaInventory.java
//   java TcSoaInventory "<SOA client java libs folder>" tc_soa_api.json [package prefix, default com.teamcenter.]
//
// The JSON answers which services / methods exist in this Teamcenter release and which Java version the jars
// need; it is also the raw material for the Teamcenter API knowledge base later. Java 11 compatible.
import java.io.File;
import java.io.IOException;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.lang.reflect.Parameter;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Enumeration;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.jar.JarEntry;
import java.util.jar.JarFile;

public class TcSoaInventory {
    static final String[] WANTED = {
        "Connection", "CredentialManager", "SessionService", "DataManagementService", "SavedQueryService",
        "StructureManagementService", "ModelObject", "ServiceData"
    };

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("usage: java TcSoaInventory <libs folder> <out.json> [package prefix]");
            System.exit(2);
        }
        File dir = new File(args[0]).getAbsoluteFile();
        String prefix = args.length > 2 ? args[2] : "com.teamcenter.";
        File[] jars = dir.listFiles((d, n) -> n.toLowerCase().endsWith(".jar"));
        if (jars == null || jars.length == 0) {
            System.err.println("no .jar files in " + dir);
            System.exit(2);
        }
        Arrays.sort(jars);
        URL[] urls = new URL[jars.length];
        for (int i = 0; i < jars.length; i++) urls[i] = jars[i].toURI().toURL();
        URLClassLoader loader = new URLClassLoader(urls, TcSoaInventory.class.getClassLoader());

        List<String> jarJson = new ArrayList<>();
        List<String> types = new ArrayList<>();
        Map<String, Integer> perPackage = new TreeMap<>();
        Map<String, List<String>> wanted = new TreeMap<>();
        int classMajorMax = 0;
        int failedClasses = 0;
        List<String> failures = new ArrayList<>();
        for (File jar : jars) {
            int count = 0;
            int major = 0;
            String error = null;
            try (JarFile jf = new JarFile(jar)) {
                Enumeration<JarEntry> en = jf.entries();
                while (en.hasMoreElements()) {
                    JarEntry e = en.nextElement();
                    String n = e.getName();
                    if (!n.endsWith(".class") || n.contains("$") || n.startsWith("META-INF")) continue;
                    String cn = n.substring(0, n.length() - 6).replace('/', '.');
                    if (major == 0) major = classMajor(jf, e);
                    if (!cn.startsWith(prefix)) continue;
                    Class<?> c;
                    try {
                        c = Class.forName(cn, false, loader);
                    } catch (Throwable t) {
                        failedClasses++;
                        if (failures.size() < 10) failures.add(cn + ": " + t);
                        continue;
                    }
                    if (!Modifier.isPublic(c.getModifiers())) continue;
                    try {
                        types.add(typeJson(c, jar.getName()));
                    } catch (Throwable t) {
                        types.add(obj("name", str(cn), "error", str(t.toString())));
                    }
                    count++;
                    String pkg = c.getPackage() == null ? "" : c.getPackage().getName();
                    perPackage.merge(pkg, 1, Integer::sum);
                    for (String w : WANTED) {
                        if (c.getSimpleName().equals(w)) wanted.computeIfAbsent(w, k -> new ArrayList<>()).add(cn);
                    }
                }
            } catch (IOException ex) {
                error = ex.toString();
            }
            classMajorMax = Math.max(classMajorMax, major);
            jarJson.add(obj(
                "file", str(jar.getName()),
                "public_types", String.valueOf(count),
                "class_version", String.valueOf(major),
                "java", str(javaOf(major)),
                "error", error == null ? "null" : str(error)));
        }

        String json = "{\n\"generated_at\": " + str(Instant.now().toString())
            + ",\n\"libs\": " + str(dir.toString())
            + ",\n\"prefix\": " + str(prefix)
            + ",\n\"java_runtime\": " + str(System.getProperty("java.version"))
            + ",\n\"jars\": [\n" + String.join(",\n", jarJson)
            + "\n],\n\"types\": [\n" + String.join(",\n", types) + "\n]\n}\n";
        Files.write(Paths.get(args[1]), json.getBytes(StandardCharsets.UTF_8));

        System.out.printf("jars: %d, public types under '%s': %d, classes not loadable: %d%n", jars.length, prefix, types.size(), failedClasses);
        for (String f : failures) System.out.println("  not loadable: " + f);
        System.out.println("newest class file version: " + classMajorMax + " (needs " + javaOf(classMajorMax) + " or later)");
        perPackage.entrySet().stream()
            .sorted((a, b) -> b.getValue() - a.getValue())
            .limit(25)
            .forEach(e -> System.out.printf("  %5d  %s%n", e.getValue(), e.getKey()));
        for (String w : WANTED) {
            List<String> hits = wanted.get(w);
            System.out.printf("%-28s %s%n", w + ":", hits == null ? "(not found)" : String.join(", ", hits));
        }
        System.out.println("written: " + Paths.get(args[1]).toAbsolutePath());
    }

    static int classMajor(JarFile jf, JarEntry e) {
        try (java.io.InputStream in = jf.getInputStream(e)) {
            byte[] h = new byte[8];
            if (in.read(h) < 8) return 0;
            return ((h[6] & 0xff) << 8) | (h[7] & 0xff);
        } catch (IOException ex) {
            return 0;
        }
    }

    static String javaOf(int major) {
        if (major <= 0) return "?";
        return major <= 48 ? "Java 1." + (major - 44) : "Java " + (major - 44);
    }

    static String typeJson(Class<?> c, String jar) {
        String kind = c.isEnum() ? "enum" : c.isInterface() ? "interface" : "class";
        List<String> members = new ArrayList<>();
        if (c.isEnum()) {
            for (Object v : c.getEnumConstants()) members.add(obj("kind", str("value"), "name", str(String.valueOf(v))));
        }
        Method[] methods = c.getDeclaredMethods();
        Arrays.sort(methods, (a, b) -> a.getName().compareTo(b.getName()));
        for (Method m : methods) {
            if (!Modifier.isPublic(m.getModifiers()) || m.isSynthetic()) continue;
            List<String> ps = new ArrayList<>();
            for (Parameter p : m.getParameters()) ps.add(obj("name", str(p.getName()), "type", str(p.getParameterizedType().getTypeName())));
            List<String> ex = new ArrayList<>();
            for (Class<?> t : m.getExceptionTypes()) ex.add(str(t.getName()));
            members.add(obj(
                "kind", str("method"),
                "name", str(m.getName()),
                "static", String.valueOf(Modifier.isStatic(m.getModifiers())),
                "returns", str(m.getGenericReturnType().getTypeName()),
                "params", "[" + String.join(", ", ps) + "]",
                "throws", "[" + String.join(", ", ex) + "]"));
        }
        for (Field f : c.getDeclaredFields()) {
            if (!Modifier.isPublic(f.getModifiers()) || f.isEnumConstant()) continue;
            members.add(obj(
                "kind", str(Modifier.isStatic(f.getModifiers()) && Modifier.isFinal(f.getModifiers()) ? "constant" : "field"),
                "name", str(f.getName()),
                "type", str(f.getGenericType().getTypeName())));
        }
        for (java.lang.reflect.Constructor<?> k : c.getConstructors()) {
            List<String> ps = new ArrayList<>();
            for (Parameter p : k.getParameters()) ps.add(obj("name", str(p.getName()), "type", str(p.getParameterizedType().getTypeName())));
            members.add(obj("kind", str("constructor"), "name", str(c.getSimpleName()), "params", "[" + String.join(", ", ps) + "]"));
        }
        List<String> nested = new ArrayList<>();
        for (Class<?> n : c.getClasses()) nested.add(str(n.getName()));
        List<String> ifaces = new ArrayList<>();
        for (Class<?> i : c.getInterfaces()) ifaces.add(str(i.getName()));
        return obj(
            "name", str(c.getName()),
            "kind", str(kind),
            "jar", str(jar),
            "super", c.getSuperclass() == null ? "null" : str(c.getSuperclass().getName()),
            "interfaces", "[" + String.join(", ", ifaces) + "]",
            "nested", "[" + String.join(", ", nested) + "]",
            "members", "[" + String.join(", ", members) + "]");
    }

    static String obj(String... kv) {
        StringBuilder sb = new StringBuilder("{");
        for (int i = 0; i < kv.length; i += 2) {
            if (i > 0) sb.append(", ");
            sb.append(str(kv[i])).append(": ").append(kv[i + 1]);
        }
        return sb.append("}").toString();
    }

    static String str(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder("\"");
        for (char ch : s.toCharArray()) {
            switch (ch) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (ch < 0x20) sb.append(String.format("\\u%04x", (int) ch));
                    else sb.append(ch);
            }
        }
        return sb.append('"').toString();
    }
}
