"""Verifier-owned decisions at the three focused JavaScript audit boundaries.

These routines do not call the writer's numeric tokenizer, model collector or
DCP carrier builder. Bounded inert literal decoding and source witnesses remain
shared syntax primitives; this is not an independent JavaScript parser.
"""

import re
from collections import defaultdict
from itertools import groupby, pairwise

from .policy import check
from .source_syntax import end, split, tokens, value, witness


def numeric_tokens(text, *, excluded_tokens):
    """Reconstruct words from Unicode character-class runs, then apply masks.

    Python's Unicode word class minus underscore is the alphanumeric universe.
    Uppercase runs split after a lower/digit run, and give their final capital
    to a following lowercase run (the acronym rule). No stemming or digit mask.
    """
    result = []
    for match in re.finditer(r"[^\W_]+", text):
        word = match.group()
        classes = ["U" if c.isupper() else "L" if c.islower() else "D" if c.isdigit() else "X" for c in word]
        runs = []
        offset = 0
        for kind, group in groupby(classes):
            length = sum(1 for _ in group)
            runs.append((kind, offset, offset + length))
            offset += length
        cuts = {0, len(word)}
        for index, (kind, start, stop) in enumerate(runs):
            if kind != "U":
                continue
            if index and runs[index - 1][0] in ("L", "D"):
                cuts.add(start)
            if stop - start > 1 and index + 1 < len(runs) and runs[index + 1][0] == "L":
                cuts.add(stop - 1)
        boundaries = sorted(cuts)
        for start, stop in pairwise(boundaries):
            token = word[start:stop].lower()
            if token not in excluded_tokens:
                result.append(token)
    return tuple(result)


def registered_models(native):
    """Join literal registrations to file-local assignment definitions.

    File admission, assignment binding, registration order and identity checks
    are owned here. Token spans and balanced literal decoding are shared only.
    The accepted syntax is the existing finite Schema/model call grammar.
    """
    result = []
    seen = set()
    candidates = []
    for metadata in native.source_meta.values():
        parts = metadata["path"].split("/")
        prefix = parts[:2] == ["server", "models"] if native.short == "mern" else (
            parts[:3] == ["backend", "src", "models"] and len(parts) > 3
            and parts[3] in ("coreModels", "appModels")
        )
        if prefix and parts[-1].endswith(".js"):
            candidates.append(metadata)
    for metadata in sorted(candidates, key=lambda item: item["path"].encode("utf8")):
        path = metadata["path"]
        text = native.source(metadata["id"]).decode("utf8")
        lexical = tokens(text)
        definitions = {}
        registrations = []
        # Maintain the nearest assignment/statement boundary while traversing
        # the raw token stream, rather than asking a model-declaration oracle.
        binding = None
        for index, token in enumerate(lexical):
            spelling = token[1]
            if spelling == ";":
                binding = None
            elif spelling == "=":
                binding = lexical[index - 1][1] if index else None
            if token[0] != "identifier" or spelling not in ("Schema", "model"):
                continue
            if index + 1 == len(lexical) or lexical[index + 1][1] != "(":
                continue
            finish = end(lexical, index + 1)
            args = [value(part, text) for part in split(lexical[index + 2:finish])]
            call = {"args": args, "start": token[2], "end": lexical[finish][3]}
            if spelling == "model":
                registrations.append(call)
                continue
            check(binding is not None, "verifier unbound Schema construction")
            check(len(args) in (1, 2) and isinstance(args[0], dict) and "object" in args[0],
                  "verifier nonliteral Schema definition")
            check(binding not in definitions, "verifier schema variable collision")
            definitions[binding] = call
        for registration in registrations:
            args = registration["args"]
            check(len(args) in (2, 3), "verifier unsupported model registration arity")
            name, reference = args[:2]
            variable = reference.get("expression") if isinstance(reference, dict) else None
            check(isinstance(name, str) and variable in definitions, "verifier unbound model schema")
            check(name not in seen, "verifier duplicate registered model identity")
            seen.add(name)
            definition = definitions[variable]
            result.append({
                "name": name, "variable": variable, "schema": definition["args"][0],
                "options": definition["args"][1] if len(definition["args"]) == 2 else None,
                "collection": args[2] if len(args) == 3 else None, "schemas": definitions, "path": path,
                "registration": witness(native, path, registration["start"], registration["end"]),
                "schema_witness": witness(native, path, definition["start"], definition["end"]),
            })
    return result


def carrier_expectations(schema, units):
    """Reconstruct DCP projections by relation and source-file joins.

    Preserve object/column/key/source-token order, co-ownership and unexecuted
    null states. Unknown endpoints and containment never become local FKs.
    """
    local_tokens = defaultdict(list)
    for relation in schema["relationships"]:
        if relation["endpoint_status"] != "KNOWN_LOCAL":
            continue
        if relation["kind"] not in {"MODEL_REFERENCE", "EXPLICIT_SQL_FOREIGN_KEY"}:
            continue
        names = local_tokens[relation["source"]]
        for token in relation["source_paths"]:
            if token not in names:
                names.append(token)
    file_objects = defaultdict(list)
    data = {}
    for obj in schema["objects"]:
        name = obj["name"]
        data[name] = {"columns": [column["path"] for column in obj["columns"]],
                      "primaryKey": list(obj["primary_key"]), "foreignKeys": list(local_tokens[name])}
        for file_id in {owner["file_id"] for owner in obj["owners"]}:
            file_objects[file_id].append(name)
    owners = []
    admitted_objects = set()
    for unit in units:
        names = list(file_objects[unit["file_id"]])
        admitted_objects.update(names)
        row = {field: unit[field] for field in ("alias", "file_id", "path", "canonical_sha256")}
        row.update(schema_objects=names, owner_count=len(names),
                   source_carrier="governed-source-view/" + unit["alias"] + ".txt")
        owners.append(row)
    object_names = [obj["name"] for obj in schema["objects"]]
    inventory = {
        "original_candidates": schema["trace"], "effective_object_names": object_names,
        "uncertainty": schema["uncertainty"], "original_candidate_count": len(schema["trace"]),
        "effective_object_count": len(object_names), "relationship_uses": len(schema["relationships"]),
        "objects_without_admitted_owners": [name for name in object_names if name not in admitted_objects],
        "labels": None, "conflicts": None, "all_unseeded": None,
    }
    return data, owners, inventory
