import com.google.gson.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.eclipse.jdt.core.JavaCore;
import org.eclipse.jdt.core.dom.*;

public final class BaselineLexical {
    static final String VERSION = "java-jdt-syntax-identifiers-v1";
    static final Gson JSON = new GsonBuilder().disableHtmlEscaping().create();
    static Map<String,Object> response() {
        Map<String,Object> r = new LinkedHashMap<>();
        r.put("protocol", "baseline-lexical-v1"); r.put("helper_version", VERSION);
        r.put("coordinate_domain", "decoded_utf16"); return r;
    }
    public static void main(String[] args) throws Exception {
        var out = new PrintWriter(new OutputStreamWriter(System.out, StandardCharsets.UTF_8), true);
        var ready = response(); ready.put("state", "ready"); ready.put("runtime", System.getProperty("java.version")); ready.put("jdt", "3.46.0"); out.println(JSON.toJson(ready));
        var in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        for (String line; (line = in.readLine()) != null;) {
            var request = JsonParser.parseString(line).getAsJsonObject();
            var r = response(); r.put("request_id", request.get("request_id").getAsString());
            var names = new ArrayList<Map<String,Object>>(); var diagnostics = new ArrayList<String>();
            r.put("identifiers", names); r.put("diagnostics", diagnostics);
            try {
                String text = request.get("text").getAsString();
                var profile = request.getAsJsonObject("syntax_profile");
                String level = profile.get("compiler_level").getAsString();
                Map<String,String> options = new HashMap<>(); JavaCore.setComplianceOptions(level, options);
                if (profile.has("compiler_options")) for (var option: profile.getAsJsonObject("compiler_options").entrySet())
                    if (option.getKey().startsWith("org.eclipse.jdt.core.compiler.")) options.put(option.getKey(), option.getValue().getAsString());
                var parser = ASTParser.newParser(AST.getJLSLatest());
                parser.setKind(ASTParser.K_COMPILATION_UNIT); parser.setResolveBindings(false); parser.setBindingsRecovery(false);
                parser.setStatementsRecovery(true); parser.setSource(text.toCharArray()); parser.setCompilerOptions(options);
                var unit = (CompilationUnit)parser.createAST(null);
                for (var p: unit.getProblems()) if (p.isError()) diagnostics.add(p.getMessage());
                unit.accept(new ASTVisitor() {
                    public boolean visit(PackageDeclaration n) {return false;}
                    public boolean visit(ImportDeclaration n) {return false;}
                    public boolean visit(Javadoc n) {return false;}
                    public boolean visit(SimpleName n) {
                        int a=n.getStartPosition(), b=a+n.getLength();
                        if(a<0 || b>text.length()) throw new IllegalArgumentException("invalid_source_name_range");
                        names.add(Map.of("spelling",text.substring(a,b),"decoded_name",n.getIdentifier(),"start",a,"end",b)); return false;
                    }
                });
                r.put("state", diagnostics.isEmpty() ? "complete" : "partial");
            } catch (Exception e) {names.clear(); r.put("state", "unavailable"); diagnostics.add(e.toString());}
            out.println(JSON.toJson(r));
        }
    }
}
