"""Authenticated bytes and Python syntax only; no shared ORM expectations."""

import ast

from .dcp_django_source import framework_bytes
from .raw import check


class Catalog:
    def __init__(self, raw, binding):
        self.raw, self.binding = raw, binding
        self.files, self.trees = {}, {}
        prefix = {"ralph": "src/", "bytedeck": "src/", "inventree": "src/backend/InvenTree/"}[raw.subject]
        for f in raw.files.values():
            if f["path"].startswith(prefix) and f["path"].endswith(".py"):
                path = f["path"][len(prefix) :]
                module = path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
                self.files[module] = {
                    "data": raw.source[f["id"]],
                    "path": f["path"],
                    "sha256": f["sha256"],
                    "file_id": f["id"],
                    "role": f["role"],
                    "is_package": path.endswith("/__init__.py"),
                }
        for (_, path), source in framework_bytes(binding).items():
            name = path.removeprefix("src/").removesuffix(".py").replace("/", ".").removesuffix(".__init__")
            if name not in self.files:
                self.files[name] = {
                    **source,
                    "is_package": path.endswith("/__init__.py"),
                    "role": "BOUND_FRAMEWORK_SOURCE",
                }

    def tree(self, module):
        check(module in self.files, "missing bound source module: " + module)
        if module not in self.trees:
            self.trees[module] = ast.parse(self.files[module]["data"], filename=self.files[module]["path"])
        return self.trees[module]

    def anchor(self, module, node):
        source = self.files[module]
        lines = source["data"].splitlines(keepends=True)
        lo = sum(map(len, lines[: node.lineno - 1])) + node.col_offset
        hi = sum(map(len, lines[: node.end_lineno - 1])) + node.end_col_offset
        out = {
            "path": source["path"],
            "file_id": source["file_id"],
            "source_sha256": source["sha256"],
            "span": [lo, hi],
            "text": source["data"][lo:hi].decode("utf-8"),
        }
        for key in ("distribution", "version", "artifact_sha256"):
            if key in source:
                out[key] = source[key]
        return out

    def aliases(self, module):
        aliases, stars = {}, []
        for n in self.tree(module).body:
            if isinstance(n, ast.Import):
                for alias in n.names:
                    aliases[alias.asname or alias.name.split(".")[0]] = (
                        alias.name if alias.asname else alias.name.split(".")[0]
                    )
            elif isinstance(n, ast.ImportFrom):
                package = module if self.files[module]["is_package"] else module.rpartition(".")[0]
                if n.level:
                    parts = package.split(".")
                    base = ".".join(parts[: len(parts) - n.level + 1])
                    prefix = ".".join(x for x in (base, n.module) if x)
                else:
                    prefix = n.module or ""
                for alias in n.names:
                    if alias.name == "*":
                        stars.append(prefix)
                    else:
                        aliases[alias.asname or alias.name] = prefix + "." + alias.name
        return aliases, stars

    def qualify(self, module, node):
        if isinstance(node, ast.Subscript):
            node = node.value
        text = ast.unparse(node)
        head, dot, tail = text.partition(".")
        aliases, stars = self.aliases(module)
        return aliases.get(head, module + "." + head) + dot + tail

    def symbol(self, name, active=()):
        """Resolve a syntactic import/re-export to its declaration, never execute it."""
        if name in active:
            return None
        parts = name.split(".")
        for split in range(len(parts) - 1, 0, -1):
            module, names = ".".join(parts[:split]), parts[split:]
            if module not in self.files:
                continue
            body = self.tree(module).body
            found = None
            for segment in names:
                matches = [
                    n
                    for n in body
                    if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == segment
                ]
                if not matches:
                    found = None
                    break
                found = matches[-1]
                body = found.body
            if found is not None:
                return module, found, name
            aliases, stars = self.aliases(module)
            if names[0] in aliases:
                return self.symbol(".".join([aliases[names[0]]] + names[1:]), active + (name,))
            for star in stars:
                result = self.symbol(star + "." + ".".join(names), active + (name,))
                if result:
                    return result
            return None
        return None

    def source_record(self, module):
        s = self.files[module]
        return {k: s[k] for k in ("path", "file_id", "sha256", "role")}
