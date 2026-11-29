"""Independent checks of evidence. Does not import the interpretation/producer code.

ORM expectations come from native FIELD/TAG/owner joins; Ent expectations use a
literal object-graph evaluator over neutral syntax. Publication requires the
source-specific XORM census, with explicit literal expected model/key inventory.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .dcp_source import read_catalog
from .intake import binding, read

XORM_MODELS = {
    "User": ("user", ["uid"]),
    "TwoFactor": ("two_factor", ["uid"]),
    "TwoFactorRecoveryCode": ("two_factor_recovery_code", ["uid", "recovery_code"]),
    "TokenRecord": ("token_record", ["uid", "user_token_id", "created_unix_time"]),
    "Account": ("account", ["account_id"]),
    "Transaction": ("transaction", ["transaction_id"]),
    "TransactionCategory": ("transaction_category", ["category_id"]),
    "TransactionTagGroup": ("transaction_tag_group", ["tag_group_id"]),
    "TransactionTag": ("transaction_tag", ["tag_id"]),
    "TransactionTagIndex": ("transaction_tag_index", ["tag_index_id"]),
    "TransactionTemplate": ("transaction_template", ["template_id"]),
    "TransactionPictureInfo": ("transaction_picture_info", ["picture_id"]),
    "UserCustomIcon": ("user_custom_icon", ["icon_id"]),
    "UserCustomExchangeRate": ("user_custom_exchange_rate", ["uid", "deleted_unix_time", "currency"]),
    "UserApplicationCloudSetting": ("user_application_cloud_setting", ["uid"]),
    "UserExternalAuth": ("user_external_auth", ["uid", "external_auth_type"]),
    "InsightsExplorer": ("insights_explorer", ["explorer_id"]),
}
GORM_MODELS = {
    "hammond": {
        "User": "users",
        "Vehicle": "vehicles",
        "UserVehicle": "user_vehicles",
        "Fillup": "fillups",
        "Expense": "expenses",
        "Setting": "settings",
        "Migration": "migrations",
        "JobLock": "job_locks",
        "Attachment": "attachments",
        "QuickEntry": "quick_entries",
        "VehicleAttachment": "vehicle_attachments",
        "VehicleAlert": "vehicle_alerts",
        "AlertOccurance": "alert_occurances",
        "Notification": "notifications",
    },
    "subtrackr": {
        "Tag": "tags",
        "Category": "categories",
        "Settings": "settings",
        "APIKey": "api_keys",
        "Subscription": "subscriptions",
        "ExchangeRate": "exchange_rates",
        "DateMigrationLog": "date_migration_logs",
    },
}
SOURCE_FILES = {"hammond": 34, "homebox": 288, "ezbookkeeping": 367, "subtrackr": 38, "seatsurfing": 97}
ADMITTED_FILES = {"hammond": 34, "homebox": 142, "ezbookkeeping": 367, "subtrackr": 37, "seatsurfing": 82}


def need(value: Any, message: str) -> None:
    if not value:
        raise ValueError(message)


def nodes(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from nodes(child)


def native_tags(catalog: dict[str, Any]) -> dict[str, dict[str, str]]:
    tags = {}
    for tag in catalog["tags"]:
        source = tag["data"]["source_text"]
        raw = source[1:-1] if source.startswith("`") else json.loads(source)
        # Independent native-carrier decoding. The observed values use JSON-compatible escapes.
        found = {}
        for m in re.finditer(r'(\w+):("(?:[^"\\]|\\.)*")', raw):
            found[m[1]] = json.loads(m[2])
        tags[tag["data"]["target"]["id"]] = found
    return tags


def check_orm(catalog: dict[str, Any], evidence: dict[str, Any]) -> dict[str, int]:
    subject = catalog["subject"]
    family = "xorm" if subject == "ezbookkeeping" else "gorm"
    expected = XORM_MODELS if family == "xorm" else GORM_MODELS[subject]
    declarations = {d["id"]: d for d in catalog["declarations"]}
    tags = native_tags(catalog)
    children = defaultdict(list)
    for d in declarations.values():
        if d["data"]["kind"] == "FIELD":
            children[d["data"]["owner"]["id"]].append(d)
    tables = [t for t in evidence["tables"] if t["family"] == family]
    need(
        set(t["model"] for t in tables) == set(expected),
        "ORM model census differs from literal source-backed expectations",
    )
    base = next(
        (
            d
            for d in declarations.values()
            if d["data"]["kind"] == "DEFINED_TYPE"
            and d["data"].get("name") == "Base"
            and d["data"]["type_text"].startswith("struct")
        ),
        None,
    )
    checked_fields = 0
    for table in tables:
        name = table["model"]
        owner = declarations[table["owner"]["native_entity_id"]]
        need(owner["data"]["name"] == name, "table native owner mismatch")
        need(
            table["table_name"]["value"] == (expected[name][0] if family == "xorm" else expected[name]),
            "table name mismatch",
        )
        native_fields = list(children[owner["id"]])
        expanded = []
        for field in native_fields:
            if field["data"].get("name") == "Base" and base:
                expanded.extend(children[base["id"]])
            else:
                expanded.append(field)
        scalar = []
        related = []
        excluded = []
        pk = []
        for field in expanded:
            d = field["data"]
            namefield = d.get("name", "")
            raw = tags.get(field["id"], {}).get(family, "")
            if raw == "-" or not namefield[:1].isupper():
                excluded.append(namefield)
                continue
            typ = d["type_text"].lstrip("[]*").split(".")[-1]
            if family == "gorm" and typ in expected:
                related.append(namefield)
                continue
            if family == "xorm":
                column = re.sub(r"(?<!^)([A-Z])", r"_\1", namefield).lower()
                ispk = bool(re.search(r"(^|\s)PK($|\s)", raw))
            else:
                column = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", namefield)
                column = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", column).lower()
                custom = re.search(r"(?:^|;)column:([^;]+)", raw)
                if custom:
                    column = custom[1]
                ispk = bool(re.search(r"(?:^|;)(?:primaryKey|primary_key)(?:;|$)", raw))
            scalar.append((namefield, column, field["id"]))
            if ispk:
                pk.append(column)
        actual = [(c["field"], c["column_name"]["value"], c["evidence"]["native_entity_id"]) for c in table["columns"]]
        # Source-order comparison must use native spans (native record ordinals are not source order).
        expected_ids = {i: (f, c) for f, c, i in scalar}
        need(
            len(actual) == len(scalar) and {i: (f, c) for f, c, i in actual} == expected_ids,
            "ORM columns, naming or native field mapping mismatch",
        )
        need(
            [c["evidence"]["start"] for c in table["columns"] if not c["embedded_via"]]
            == sorted(c["evidence"]["start"] for c in table["columns"] if not c["embedded_via"]),
            "field order changed",
        )
        need(
            set(c["field"] for c in table["relationships"]) == set(related), "association treated as scalar or omitted"
        )
        need(set(c["field"] for c in table["excluded_fields"]) == set(excluded), "ignored field mismatch")
        if family == "xorm":
            need(table["primary_key"]["columns"] == expected[name][1], "literal XORM primary-key expectation")
        else:
            need(set(table["primary_key"]["columns"] or []) == set(pk or ["id"]), "GORM key/default distinction")
            if pk:
                need(table["primary_key"]["state"] == "EXPLICIT_SOURCE", "explicit key origin")
            else:
                need(table["primary_key"]["state"] == "FRAMEWORK_DERIVED", "inferred ID must not be called explicit")
        checked_fields += len(actual)
    return {"orm_models_checked": len(tables), "native_scalar_fields_checked": checked_fields}


def ent_graph(trees: dict[str, Any], catalog: dict[str, Any], evidence: dict[str, Any]) -> dict[str, int]:
    file = next(f for f in catalog["files"] if f["data"]["path"].endswith("/ent/migrate/schema.go"))
    tree = trees[file["id"]]
    expressions = {}
    for d in tree["Decls"]:
        if d["kind"] == "GenDecl":
            for spec in d["Specs"]:
                if spec["kind"] == "ValueSpec":
                    for n, v in zip(spec["Names"], spec["Values"], strict=False):
                        expressions[n["Name"]] = v
    cache = {}

    def eval_node(n):
        if n is None:
            return None
        kind = n["kind"]
        if kind == "BasicLit":
            return n.get("decoded", int(n["Value"]) if n["Value"].isdigit() else n["Value"])
        if kind in {"UnaryExpr", "ParenExpr"}:
            return eval_node(n["X"])
        if kind == "Ident":
            name = n["Name"]
            if name in expressions and name not in cache:
                cache[name] = eval_node(expressions[name])
            return cache.get(name, name)
        if kind == "IndexExpr":
            return eval_node(n["X"])[eval_node(n["Index"])]
        if kind == "CompositeLit":
            el = n["Elts"]
            if el and el[0]["kind"] == "KeyValueExpr":
                return {v["Key"]["Name"]: eval_node(v["Value"]) for v in el}
            return [eval_node(v) for v in el]
        if kind == "SelectorExpr":
            return n["Sel"]["Name"]
        return {"uninterpreted_type": kind}

    tables = eval_node({"kind": "Ident", "Name": "Tables"})
    need(len(tables) == 19, "Literal Ent registry count")
    for n in nodes(tree):
        if n.get("kind") != "AssignStmt":
            continue
        for left, right in zip(n["Lhs"], n["Rhs"], strict=False):
            if left.get("kind") == "SelectorExpr" and left["Sel"]["Name"] == "RefTable":
                # left.X is Table.ForeignKeys[index], independently evaluated into the shared literal object.
                idx = left["X"]
                sel = idx["X"]
                owner = eval_node(sel["X"])
                owner[sel["Sel"]["Name"]][eval_node(idx["Index"])]["RefTable"] = eval_node(right)
    actual = {t["table_name"]["value"]: t for t in evidence["tables"] if t["family"] == "ent"}
    need(set(actual) == {t["Name"] for t in tables}, "Ent table registry membership")
    fks = 0
    cols = 0
    for table in tables:
        a = actual[table["Name"]]
        need([c["name"] for c in a["columns"]] == [c["Name"] for c in table["Columns"]], "Ent column graph mismatch")
        need(a["primary_key"]["columns"] == [c["Name"] for c in table["PrimaryKey"]], "Ent primary keys mismatch")
        expect = [
            ([c["Name"] for c in fk["Columns"]], fk["RefTable"]["Name"], [c["Name"] for c in fk["RefColumns"]])
            for fk in table.get("ForeignKeys", [])
        ]
        observed = [
            ([c["name"] for c in fk["columns"]], fk["ref_table"], [c["name"] for c in fk["ref_columns"]])
            for fk in a["foreign_keys"]
        ]
        need(expect == observed, "Ent FK endpoint graph mismatch")
        cols += len(table["Columns"])
        fks += len(expect)
    return {"ent_tables_checked": len(tables), "ent_columns_checked": cols, "ent_foreign_keys_checked": fks}


def check(directory: Path, submitted: dict[str, Any] | None = None) -> dict[str, Any]:
    catalog = read_catalog(directory)
    # Compare the neutral projection to the authenticated original record catalog;
    # a resealed compact catalog cannot become its own scientific oracle.
    from itertools import zip_longest

    import ijson

    need(catalog["projection"]["parent"] == binding(directory / "catalog.json"), "projection parent changed")
    fields = set(catalog["projection"]["retained_record_data_fields"])
    for key in ["files", "declarations", "tags", "imports"]:
        with (directory / "catalog.json").open("rb") as stream:
            for original, compact in zip_longest(ijson.items(stream, key + ".item"), catalog[key]):
                need(original is not None and compact is not None, "projection row count differs")
                expected = (
                    original
                    if key == "files"
                    else {
                        "id": original["id"],
                        "family": original["family"],
                        "pointer": original["pointer"],
                        "data": {k: v for k, v in original["data"].items() if k in fields},
                    }
                )
                need(compact == expected, "projection record differs from authenticated original")
    evidence = submitted if submitted is not None else read(directory / "candidates/source-evidence.json")
    need(evidence["status"] == "NOT_METHOD_INPUT", "candidate cannot masquerade as method input")
    need(evidence["native_members"] == catalog["native_members"], "native evidence binding")
    need(evidence["catalog"] == binding(directory / "catalog.json"), "catalog evidence binding")
    need(evidence["syntax"] == binding(directory / "syntax.jsonl"), "syntax evidence binding")
    sources = {
        f["id"]: (directory / f["source_snapshot"]).read_bytes() for f in catalog["files"] if "source_snapshot" in f
    }
    files = {f["id"]: f for f in catalog["files"]}
    decls = {d["id"]: d for d in catalog["declarations"]}
    source_count = 0
    for fid, data in sources.items():
        need(hashlib.sha256(data).hexdigest() == files[fid]["data"]["sha256"], "source byte integrity")
        source_count += 1
    witnesses = 0
    for obj in nodes(evidence):
        if set(("file_id", "file_pointer", "source_sha256", "span_sha256", "start", "end")) <= set(obj):
            fid = obj["file_id"]
            source = sources[fid]
            need(obj["file_pointer"] == files[fid]["pointer"], "raw file ordinal mismatch")
            need(
                obj["source_path"] == files[fid]["data"]["path"]
                and obj["source_sha256"] == files[fid]["data"]["sha256"],
                "source identity mismatch",
            )
            need(0 <= obj["start"] <= obj["end"] <= len(source), "witness span bounds")
            need(
                hashlib.sha256(source[obj["start"] : obj["end"]]).hexdigest() == obj["span_sha256"],
                "witness bytes mismatch",
            )
            if obj["native_entity_id"]:
                d = decls[obj["native_entity_id"]]
                need(
                    d["pointer"] == obj["native_entity_pointer"] and d["data"]["file"]["id"] == fid,
                    "native entity join mismatch",
                )
                need(
                    d["data"]["span"]["start"] <= obj["start"] <= obj["end"] <= d["data"]["span"]["end"],
                    "native owner span mismatch",
                )
            witnesses += 1
    subject = catalog["subject"]
    stats = {"source_files_checked": source_count, "witnesses_checked": witnesses}
    need(source_count == SOURCE_FILES[subject], "source-file denominator")
    eligible = set()
    byfile = defaultdict(list)
    for d in decls.values():
        byfile[d["data"]["file"]["id"]].append(d)
    for fid, f in files.items():
        d = f["data"]
        if (
            (d["origin"], d["role"], d["membership"], d["semantic_inclusion"], d["parse_status"])
            == ("AUTHORED", "PRODUCTION", "ACTIVE", "SELECTED", "OK")
            and d["path"].endswith(".go")
            and any(r["data"].get("name") != "_" and r["data"]["kind"] != "BLANK_BINDING" for r in byfile[fid])
        ):
            eligible.add(fid)
    need(
        len(eligible) == ADMITTED_FILES[subject] and {m["file_id"] for m in evidence["file_mapping"]} == eligible,
        "file-axis membership",
    )
    owner_files = defaultdict(set)
    for t in evidence["tables"]:
        if t.get("owner_role") not in {
            "GENERATED_CORROBORATION_NOT_ADMITTED_UNIT",
            "SCHEMA_DECLARATION_SITE_NOT_AUTOMATIC_MODEL_OWNER",
        }:
            owner_files[t["owner"]["file_id"]].add(t["table_name"]["value"])
    for mapping in evidence.get("authored_ent_owner_mappings", []):
        owner_files[mapping["owner"]["file_id"]].add(mapping["table"])
        need(mapping["owner"]["file_id"] in eligible, "generated source admitted as named model owner")
    for m in evidence["file_mapping"]:
        need(
            set(m["candidate_tables"]) == owner_files[m["file_id"]]
            and m["cardinality"] == len(owner_files[m["file_id"]]),
            "ownership cardinality mismatch",
        )
        if m["cardinality"] == 0:
            need(m["state"] == "OWNERSHIP_NOT_ESTABLISHED", "absence promoted to confirmed nonpersistent")
    need(evidence["populations"]["authored_file_units"] == len(eligible), "file denominator changed")
    need(
        evidence["populations"]["column_candidates"] == sum(len(t["columns"]) for t in evidence["tables"]),
        "column denominator changed",
    )
    need(
        evidence["populations"]["table_declaration_candidates"] == len(evidence["tables"]), "table denominator changed"
    )
    need(
        evidence["populations"]["complete_effective_table_universe"] is None,
        "candidate subset promoted to effective universe",
    )
    if subject in {"hammond", "subtrackr", "ezbookkeeping"}:
        stats.update(check_orm(catalog, evidence))
    if subject == "homebox":
        native_owners = {
            d["data"]["owner"]["id"]
            for d in decls.values()
            if d["data"]["kind"] == "FIELD"
            and d["data"].get("type_text") == "ent.Schema"
            and "/ent/schema/" in files[d["data"]["file"]["id"]]["data"]["path"]
        }
        need(
            {m["owner"]["native_entity_id"] for m in evidence["authored_ent_owner_mappings"]} == native_owners
            and len(native_owners) == 18,
            "Ent authored owner census",
        )
        for mapping in evidence["authored_ent_owner_mappings"]:
            declaration = decls[mapping["owner"]["native_entity_id"]]
            model = declaration["data"]["name"]
            package = model.lower()
            need(mapping["model"] == model, "Ent native model name")
            generated = mapping["generated_table_constant"]
            gf = files[generated["file_id"]]
            need(
                gf["data"]["origin"] == "GENERATED" and gf["data"]["path"].endswith(f"/ent/{package}/{package}.go"),
                "Ent PackageDir owner join",
            )
            literal = sources[generated["file_id"]][generated["start"] : generated["end"]].decode()
            need(json.loads(literal) == mapping["table"], "Ent Table literal mapping")
            native_constants = [
                d
                for d in decls.values()
                if d["data"]["file"]["id"] == generated["file_id"] and d["data"].get("name") == "Table"
            ]
            need(
                len(native_constants) == 1
                and native_constants[0]["data"]["kind"] == "GLOBAL_CONST"
                and sources[generated["file_id"]][
                    native_constants[0]["data"]["span"]["end"] : generated["start"]
                ].strip()
                == b"=",
                "Ent native Table constant declaration",
            )
        target = next(f["id"] for f in catalog["files"] if f["data"]["path"].endswith("/ent/migrate/schema.go"))
        trees = {}
        for line in (directory / "syntax.jsonl").open(encoding="utf-8"):
            row = json.loads(line)
            if row["id"] == target:
                trees[target] = row["syntax"]
                break
        stats.update(ent_graph(trees, catalog, evidence))
    from .dcp_sqlcheck import verify_sql

    stats.update(verify_sql(directory, catalog, evidence))
    need(not (directory / "candidates/data.json").exists(), "partial method input forbidden")
    return {
        "status": "PASS",
        "subject": subject,
        "scope": "Fresh independent native FIELD/TAG/owner reconstruction for ORM; independent literal-object graph evaluation for generated Ent; all witness bytes, identities, file membership, ownership and candidate denominators. Independent source-literal evaluation and SQL lexical CREATE column/PK/FK checks including omitted target columns; SQL discovery-marker completeness. Migration statements are declarations, not a verified effective schema.",
        **stats,
        "evidence": binding(directory / "candidates/source-evidence.json") if submitted is None else None,
    }
