// Syntax-only tree reader for the already authenticated source bytes.
// It never loads packages, resolves imports, type-checks, or executes target code.
package main

import (
    "bufio"
    "encoding/json"
    "fmt"
    "go/ast"
    "go/parser"
    "go/token"
    "os"
    "reflect"
    "strconv"
)

var fset *token.FileSet

func convert(v reflect.Value) interface{} {
    if !v.IsValid() { return nil }
    if v.Kind()==reflect.Interface || v.Kind()==reflect.Ptr {
        if v.IsNil() { return nil }; return convert(v.Elem())
    }
    switch v.Kind() {
    case reflect.Struct:
        typ:=v.Type(); out:=map[string]interface{}{"kind":typ.Name()}
        if v.CanAddr() {
            if n,ok:=v.Addr().Interface().(ast.Node); ok {
                out["start"]=fset.Position(n.Pos()).Offset; out["end"]=fset.Position(n.End()).Offset
            }
        }
        for i:=0;i<v.NumField();i++ {
            name:=typ.Field(i).Name
            switch name { case "Obj","Scope","Unresolved","Doc","Comment","Comments": continue }
            if typ.Field(i).Type==reflect.TypeOf(token.Pos(0)) { continue }
            out[name]=convert(v.Field(i))
        }
        if b,ok:=v.Addr().Interface().(*ast.BasicLit); ok {
            if b.Kind==token.STRING || b.Kind==token.CHAR {
                if s,e:=strconv.Unquote(b.Value); e==nil {out["decoded"]=s}
            }
        }
        return out
    case reflect.Slice:
        a:=make([]interface{},v.Len()); for i:=range a {a[i]=convert(v.Index(i))}; return a
    case reflect.String: return v.String()
    case reflect.Bool: return v.Bool()
    case reflect.Int,reflect.Int64,reflect.Int32: return v.Int()
    }
    return nil
}

func main() {
    scanner:=bufio.NewScanner(os.Stdin); scanner.Buffer(make([]byte,4096),16*1024*1024)
    enc:=json.NewEncoder(os.Stdout)
    for scanner.Scan() {
        var req struct {Path string `json:"path"`; ID string `json:"id"`}
        if err:=json.Unmarshal(scanner.Bytes(),&req);err!=nil {panic(err)}
        src,err:=os.ReadFile(req.Path);if err!=nil {panic(err)}
        fset=token.NewFileSet()
        f,err:=parser.ParseFile(fset,req.ID,src,parser.SkipObjectResolution|parser.AllErrors)
        result:=map[string]interface{}{"id":req.ID,"path":req.Path,"syntax":convert(reflect.ValueOf(f))}
        if err!=nil {result["error"]=err.Error()}
        if err:=enc.Encode(result);err!=nil {panic(err)}
    }
    if err:=scanner.Err();err!=nil {fmt.Fprintln(os.Stderr,err);os.Exit(1)}
}
