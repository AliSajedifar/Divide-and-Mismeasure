"""Strict data-only artifact access with once-per-invocation verification."""
import csv
import io
import json
import math
from pathlib import Path
import zipfile
from collections import Counter
from .contracts import InputError, require, digest

def pairs(items):
    obj = {}
    for key, value in items:
        require(key not in obj, "DUPLICATE_JSON_KEY", key)
        obj[key] = value
    return obj

def strict_json(raw, legacy=False):
    sentinel = object()
    def constant(value):
        if legacy and value == "NaN":
            return sentinel
        raise InputError("NONFINITE_JSON", value)
    try:
        obj = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, UnicodeError) as exc:
        raise InputError("MALFORMED_JSON", str(exc)) from exc
    warnings = []
    def walk(value, path=()):
        if value is sentinel:
            require(len(path) == 3 and path[0] == "primary_cells" and isinstance(path[1], int) and path[2] == "effective_overlay_id", "NONFINITE_JSON", str(path))
            warnings.append("/" + "/".join(map(str, path)))
            return None
        if isinstance(value, float):
            require(math.isfinite(value), "NONFINITE_JSON", str(path))
        if isinstance(value, dict):
            return {k: walk(v, path + (k,)) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, path + (i,)) for i, v in enumerate(value)]
        return value
    # Avoid copying large canonical object graphs in the ordinary strict route.
    if legacy:
        obj = walk(obj)
    else:
        def finite(value):
            if isinstance(value, float):
                require(math.isfinite(value), "NONFINITE_JSON")
            elif isinstance(value, dict):
                for v in value.values(): finite(v)
            elif isinstance(value, list):
                for v in value: finite(v)
        finite(obj)
    return obj, warnings

def csv_rows(raw, delimiter=","):
    csv.field_size_limit(8 * 1024 * 1024)
    try:
        return list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter=delimiter, strict=True))
    except (csv.Error, UnicodeError) as exc:
        raise InputError("MALFORMED_CSV", str(exc)) from exc

def text_bytes(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise InputError("INVALID_TEXT_ENCODING", str(exc)) from exc

def artifact_ref(ref):
    if isinstance(ref, str): ref = {"path": ref}
    require(isinstance(ref, dict) and isinstance(ref.get("path"), str), "INVALID_ARTIFACT_REF")
    require(ref.get("member") is None or isinstance(ref["member"], str), "INVALID_ARTIFACT_MEMBER")
    return ref

class Artifacts:
    def __init__(self, base, roots=None):
        self.base = Path(base).resolve()
        self.roots = roots or {}
        self.observed, self.cache, self.manifests = {}, {}, {}
        self.member_counts = {}
        self.warnings = []

    def path(self, value):
        require(isinstance(value, str), "INVALID_ARTIFACT_REF")
        for old, new in self.roots.items():
            if value == old or value.startswith(old.rstrip("/\\") + "/") or value.startswith(old.rstrip("/\\") + "\\"):
                suffix = value[len(old):].strip("/\\").replace("\\", "/")
                value = str(Path(new).joinpath(*suffix.split("/")))
                break
        p = Path(value)
        return p.resolve() if p.is_absolute() else (self.base / p).resolve()

    def _manifest(self, path):
        if path in self.manifests:
            return self.manifests[path]
        entries = {}
        def register(name, physical, rec):
            require(isinstance(name, str) and isinstance(physical, str) and name and physical, "UNSUPPORTED_ARCHIVE_MANIFEST")
            item = dict(rec, physical=physical)
            previous = entries.get(name, {})
            conflict = previous.get('_ambiguous') or any(previous.get(k) is not None and item.get(k) is not None and previous[k] != item[k] for k in ('physical', 'sha256', 'bytes'))
            entries[name] = dict(previous, **item)
            if conflict: entries[name]['_ambiguous'] = True
        def declaration(name, physical, rec):
            register(name, physical, rec)
            if name != physical: register(physical, physical, rec)
        with zipfile.ZipFile(path) as z:
            self.member_counts[path] = Counter(z.namelist())
            if "MANIFEST.json" in z.namelist():
                require(self.member_counts[path]['MANIFEST.json'] == 1, 'AMBIGUOUS_ARCHIVE_MEMBER', 'MANIFEST.json')
                obj, _ = strict_json(z.read("MANIFEST.json"))
                if isinstance(obj, list):
                    for rec in obj:
                        require(isinstance(rec, dict) and "logical" in rec and "payload" in rec, "UNSUPPORTED_ARCHIVE_MANIFEST")
                        declaration(rec['logical'], rec['payload'], rec)
                    self.manifests[path] = entries
                    return entries
                require(isinstance(obj, dict), "UNSUPPORTED_ARCHIVE_MANIFEST")
                payloads = obj.get("payloads", [])
                if isinstance(payloads, dict):
                    require(all(isinstance(v, dict) for v in payloads.values()), 'UNSUPPORTED_ARCHIVE_MANIFEST')
                    payloads = [dict(v, path=k) for k, v in payloads.items()]
                require(isinstance(payloads, list), 'UNSUPPORTED_ARCHIVE_MANIFEST')
                for rec in payloads:
                    require(isinstance(rec, dict), 'UNSUPPORTED_ARCHIVE_MANIFEST')
                    name = rec.get("path", rec.get("payload"))
                    if name: declaration(name, name, rec)
                require(isinstance(obj.get('logical_files', []), list) and isinstance(obj.get('aliases', []), list), 'UNSUPPORTED_ARCHIVE_MANIFEST')
                for rec in obj.get("logical_files", []):
                    require(isinstance(rec, dict), 'UNSUPPORTED_ARCHIVE_MANIFEST')
                    declaration(rec.get('name'), rec.get('payload'), rec)
                for rec in obj.get("aliases", []):
                    if isinstance(rec, dict):
                        name = rec.get("name", rec.get("path", rec.get("alias")))
                        target = rec.get("payload", rec.get("target"))
                        if name and target: declaration(name, target, rec)
                    else: raise InputError('UNSUPPORTED_ARCHIVE_MANIFEST')
        self.manifests[path] = entries
        return entries

    def read(self, ref, *, with_observation=False):
        original = ref
        ref = artifact_ref(ref)
        path = self.path(ref["path"])
        member = ref.get("member")
        expected = ref.get("sha256", ref.get("expected_sha256"))
        expected_bytes = ref.get("bytes")
        try:
            if member:
                saved = self._manifest(path).get(member, {})
                require(not saved.get('_ambiguous'), 'AMBIGUOUS_ARCHIVE_ALIAS', member)
                member = saved.get("physical", member)
                physical = self.manifests[path].get(member, {})
                require(not physical.get('_ambiguous'), 'AMBIGUOUS_ARCHIVE_ALIAS', member)
                require(self.member_counts[path][member] <= 1, 'AMBIGUOUS_ARCHIVE_MEMBER', member)
                saved = dict(physical, **saved)
                if saved.get("sha256") and expected:
                    require(saved["sha256"] == expected, "CONTRADICTORY_EXPECTED_DIGEST", str(ref))
                expected = expected or saved.get("sha256")
                require(expected_bytes is None or saved.get('bytes') is None or expected_bytes == saved['bytes'], 'CONTRADICTORY_EXPECTED_SIZE', str(ref))
                expected_bytes = expected_bytes if expected_bytes is not None else saved.get("bytes")
            key = str(path) + ("!" + member if member else "")
            if key in self.cache:
                raw = self.cache[key]
            elif member:
                with zipfile.ZipFile(path) as z: raw = z.read(member)
            else:
                raw = path.read_bytes()
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            raise InputError("ARTIFACT_NOT_AVAILABLE", str(ref), "UNAVAILABLE") from exc
        observed = self.observed.get(key)
        sha = observed["observed_sha256"] if observed and key in self.cache else digest(raw)
        require(expected is None or sha == expected, "ARTIFACT_DIGEST_MISMATCH", key)
        require(expected_bytes is None or len(raw) == expected_bytes, "ARTIFACT_SIZE_MISMATCH", key)
        self.observed[key] = {"original_locator": original, "path": str(path), "member": member, "bytes": len(raw), "observed_sha256": sha, "expected_sha256": expected, "verification": "MATCH" if expected else "OBSERVED_ONLY"}
        if len(raw) <= 1024 * 1024: self.cache[key] = raw
        return (raw, self.observed[key]) if with_observation else raw

    def json(self, ref, legacy=False, *, with_observation=False):
        raw, observation = self.read(ref, with_observation=True)
        obj, warnings = strict_json(raw, legacy)
        if warnings: self.warnings.append({"reason_code": "LEGACY_NULLABLE_OVERLAY_NAN", "paths": warnings, "artifact": ref})
        return (obj, observation) if with_observation else obj

    def zip_ref(self, path, member, **kwargs):
        return {"path": path, "member": member, **kwargs}
