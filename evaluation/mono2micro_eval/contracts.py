"""Small shared contracts and deterministic scientific input failures."""
from dataclasses import dataclass, field
import hashlib
import json

PROFILE = "mono2micro_static_candidate_v1.3"
METHODS = ("msextractor", "hierdec", "mo2om", "rldec", "magnet", "data-centric", "monoembed")
METRICS = ("SM", "ICP", "IFN", "NED", "CHD", "CHM", "ARI", "PairPRF")
COUNT_MODES = ("CALLSITE_TARGET_ENTITY", "DISTINCT_METHOD_PAIR", "BINARY_ENTITY_PAIR")
IDS = dict(zip(METRICS, ("SM_density_ordered_v1", "ICP_static_logplus1_system_v1", "IFN_entity_provider_v1", "NED_entity_5_20_v1", "CHD_service_v1", "CHM_service_v1", "ARI_v1", "PairPRF_v1")))

class InputError(Exception):
    def __init__(self, reason, detail="", status="INVALID"):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.status = reason, detail, status
    def record(self):
        return {"status": self.status, "reason_code": self.reason, "detail": self.detail}

class PreflightError(InputError):
    """A rejected request before processing; never a completed packet finding."""

def artifact_role(artifacts, role):
    require(role in artifacts and artifacts[role] is not None, "ARTIFACT_ROLE_NOT_AVAILABLE", role, "UNAVAILABLE")
    require(isinstance(artifacts[role], (str, dict)), "INVALID_ARTIFACT_REF", role)
    return artifacts[role]

def require(condition, reason, detail="", status="INVALID"):
    if not condition:
        raise InputError(reason, detail, status)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def stable(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode())

def unique_index(rows, key):
    require(isinstance(rows, list), "INVALID_RECORD_LIST", key)
    result = {}
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get(key), str) and row[key] not in result, "DUPLICATE_OR_MISSING_ID", key)
        result[row[key]] = row
    return result

def fields(value, required, reason):
    """Validate known JSON boundaries without catching programming exceptions."""
    require(isinstance(value, dict) and all(k in value and isinstance(value[k], typ) for k, typ in required.items()), reason)
    return value

@dataclass
class Candidate:
    candidate_id: str
    memberships: list
    unit: str = "TYPE"
    representative: bool = True
    role: str = "FINAL_CANDIDATE"
    issues: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

def outcome(status="VALUE", reason=None, value=None, support=None, raw=None):
    return {"status": status, "reason_code": reason, "value": value,
            "raw_value": value if raw is None else raw, "support": support or {}}

def unavailable(reason):
    return outcome("UNAVAILABLE", reason)
