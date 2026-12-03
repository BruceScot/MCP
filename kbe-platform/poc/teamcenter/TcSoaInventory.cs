// Teamcenter SOA .NET client inventory (M0 probe, see kbe-platform/docs/TEAMCENTER_M0.md).
//
// Loads every DLL of the SOA client kit by reflection and writes the public API (types, methods, properties,
// enum values) to JSON. Needs no reference to the Teamcenter assemblies at compile time and no Teamcenter server:
//
//   csc /out:TcSoaInventory.exe TcSoaInventory.cs
//   TcSoaInventory.exe <soa client .NET bin folder> tc_soa_api.json [namespace prefix, default "Teamcenter."]
//
// The JSON answers which services / methods exist in this Teamcenter release, and is the raw material for the
// knowledge base later (like the CATIA type library export). Written for C# 5 (the .NET Framework csc.exe).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;

public static class TcSoaInventory
{
    static string binDir;

    public static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("usage: TcSoaInventory.exe <bin folder> <out.json> [namespace prefix]");
            return 2;
        }
        binDir = Path.GetFullPath(args[0]);
        string outPath = args[1];
        string prefix = args.Length > 2 ? args[2] : "Teamcenter.";
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;

        var assemblies = new List<string>();
        var types = new List<string>();
        var counts = new SortedDictionary<string, int>();
        var names = new List<string>();
        int loaded = 0, failed = 0;
        foreach (string dll in Directory.GetFiles(binDir, "*.dll").OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
        {
            Assembly asm;
            try
            {
                asm = Assembly.LoadFrom(dll);
            }
            catch (Exception ex)
            {
                failed++;
                assemblies.Add(Obj("file", Str(Path.GetFileName(dll)), "error", Str(ex.GetType().Name + ": " + ex.Message)));
                continue;
            }
            loaded++;
            Type[] found;
            string loadError = null;
            try
            {
                found = asm.GetTypes();
            }
            catch (ReflectionTypeLoadException ex)
            {
                found = ex.Types.Where(t => t != null).ToArray();
                loadError = "some types could not be loaded: " + string.Join("; ",
                    ex.LoaderExceptions.Where(e => e != null).Select(e => e.Message).Distinct().Take(5));
            }
            assemblies.Add(Obj(
                "file", Str(Path.GetFileName(dll)),
                "name", Str(asm.GetName().Name),
                "version", Str(asm.GetName().Version.ToString()),
                "runtime", Str(asm.ImageRuntimeVersion),
                "framework", Str(Framework(asm)),
                "error", loadError == null ? "null" : Str(loadError)));
            foreach (Type t in found)
            {
                if (!t.IsPublic || t.FullName == null || !t.FullName.StartsWith(prefix, StringComparison.Ordinal)) continue;
                try
                {
                    types.Add(TypeJson(t, asm.GetName().Name));
                }
                catch (Exception ex)
                {
                    types.Add(Obj("name", Str(t.FullName), "error", Str(ex.Message)));
                }
                string ns = t.Namespace ?? "";
                int n;
                counts.TryGetValue(ns, out n);
                counts[ns] = n + 1;
                names.Add(t.FullName);
            }
        }

        string json = "{\n\"generated_at\": " + Str(DateTime.UtcNow.ToString("o")) +
            ",\n\"bin\": " + Str(binDir) +
            ",\n\"prefix\": " + Str(prefix) +
            ",\n\"assemblies\": [\n" + string.Join(",\n", assemblies) +
            "\n],\n\"types\": [\n" + string.Join(",\n", types) + "\n]\n}\n";
        File.WriteAllText(outPath, json, new UTF8Encoding(false));

        Console.WriteLine("assemblies loaded: {0}, failed: {1}; public types under '{2}': {3}", loaded, failed, prefix, types.Count);
        foreach (var kv in counts.OrderByDescending(kv => kv.Value).Take(25))
            Console.WriteLine("  {0,5}  {1}", kv.Value, kv.Key);
        // Where the services the platform needs first live in this release (looked up by simple name).
        foreach (string key in new[] { "Connection", "ICredentialManager", "SessionService", "DataManagementService", "SavedQueryService" })
        {
            var hits = names.Where(x => x == key || x.EndsWith("." + key, StringComparison.Ordinal)).ToList();
            Console.WriteLine("{0,-22} {1}", key + ":", hits.Count > 0 ? string.Join(", ", hits) : "(not found)");
        }
        Console.WriteLine("written: " + Path.GetFullPath(outPath));
        return 0;
    }

    static Assembly Resolve(object sender, ResolveEventArgs e)
    {
        string path = Path.Combine(binDir, new AssemblyName(e.Name).Name + ".dll");
        return File.Exists(path) ? Assembly.LoadFrom(path) : null;
    }

    static string Framework(Assembly asm)
    {
        foreach (CustomAttributeData a in asm.GetCustomAttributesData())
            if (a.AttributeType.Name == "TargetFrameworkAttribute" && a.ConstructorArguments.Count > 0)
                return Convert.ToString(a.ConstructorArguments[0].Value);
        return "";
    }

    static string TypeJson(Type t, string assembly)
    {
        string kind = t.IsEnum ? "enum" : t.IsInterface ? "interface" : t.IsValueType ? "struct" : "class";
        const BindingFlags flags = BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;
        var members = new List<string>();
        if (t.IsEnum)
        {
            foreach (string n in Enum.GetNames(t)) members.Add(Obj("kind", Str("value"), "name", Str(n)));
        }
        else
        {
            foreach (MethodInfo m in t.GetMethods(flags).Where(m => !m.IsSpecialName).OrderBy(m => m.Name))
                members.Add(Obj(
                    "kind", Str("method"),
                    "name", Str(m.Name),
                    "static", m.IsStatic ? "true" : "false",
                    "returns", Str(TypeName(m.ReturnType)),
                    "params", "[" + string.Join(", ", m.GetParameters().Select(p =>
                        Obj("name", Str(p.Name), "type", Str(TypeName(p.ParameterType))))) + "]"));
            foreach (PropertyInfo p in t.GetProperties(flags).OrderBy(p => p.Name))
                members.Add(Obj(
                    "kind", Str("property"),
                    "name", Str(p.Name),
                    "type", Str(TypeName(p.PropertyType)),
                    "readonly", p.CanWrite ? "false" : "true"));
            foreach (FieldInfo f in t.GetFields(flags).Where(f => f.IsLiteral || f.IsInitOnly).OrderBy(f => f.Name))
                members.Add(Obj("kind", Str("constant"), "name", Str(f.Name), "type", Str(TypeName(f.FieldType))));
        }
        return Obj(
            "name", Str(t.FullName),
            "kind", Str(kind),
            "assembly", Str(assembly),
            "base", t.BaseType == null ? "null" : Str(TypeName(t.BaseType)),
            "interfaces", "[" + string.Join(", ", t.GetInterfaces().Select(i => Str(TypeName(i)))) + "]",
            "members", "[" + string.Join(", ", members) + "]");
    }

    static string TypeName(Type t)
    {
        if (t.IsByRef) return TypeName(t.GetElementType()) + "&";
        if (t.IsArray) return TypeName(t.GetElementType()) + "[]";
        if (t.IsGenericType)
        {
            string n = t.GetGenericTypeDefinition().FullName ?? t.Name;
            int tick = n.IndexOf('`');
            return (tick > 0 ? n.Substring(0, tick) : n) + "<" + string.Join(", ", t.GetGenericArguments().Select(TypeName)) + ">";
        }
        return t.FullName ?? t.Name;
    }

    static string Obj(params string[] kv)
    {
        var sb = new StringBuilder("{");
        for (int i = 0; i < kv.Length; i += 2)
        {
            if (i > 0) sb.Append(", ");
            sb.Append(Str(kv[i])).Append(": ").Append(kv[i + 1]);
        }
        return sb.Append("}").ToString();
    }

    static string Str(string s)
    {
        if (s == null) return "null";
        var sb = new StringBuilder("\"");
        foreach (char c in s)
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                default:
                    if (c < 0x20) sb.AppendFormat("\\u{0:x4}", (int)c);
                    else sb.Append(c);
                    break;
            }
        }
        return sb.Append("\"").ToString();
    }
}
