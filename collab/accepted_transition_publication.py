"""Atomic publication of an Issue #71 accepted collaboration result (Issue #72)."""
from __future__ import annotations
import hashlib, json, os, re, shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from jsonschema import Draft202012Validator
from .artifacts import canonical_json_bytes
from .filesystem import reject_symlink, write_text_atomic

SCHEMA_DIR=Path(__file__).resolve().parents[1]/"schemas"
IDENTITY_KEYS=frozenset({"state","boundary","responsibility","intent","authority","obligation","candidate","baseline","configuration","policy","validator","repositoryManifest"})
PRESERVED_FIELDS=("schemaVersion","captureId","stateIdentityNormalizationVersion","observations","relationships","controllingState","workingState","candidate","classifications","verification","completeness","consistency","limitations")
SHA=re.compile(r"^[0-9a-f]{64}$")
PUBLICATION_ID=re.compile(r"^sha256:publication:v1:([0-9a-f]{64})$")
UNIT_KEY=re.compile(r"^[0-9a-f]{64}$")
class PublicationError(ValueError): pass
class StalePublication(PublicationError): pass
class ConflictingReplay(PublicationError): pass
class CorruptPublication(PublicationError): pass
@dataclass(frozen=True)
class PublicationInput:
    prior_state: Mapping[str,Any]
    acceptance: Mapping[str,Any]
    controlling_identities: Mapping[str,str]
    receipts: Mapping[str,bytes]
    artifacts: Mapping[str,bytes]
    invalidated_receipt_ids: tuple[str,...]=()
    bootstrap: bool=False
@dataclass(frozen=True)
class PublicationResult:
    status: str
    unit_id: str
    unit_key: str
    state_identity: str

def _load_schema(name): return json.loads((SCHEMA_DIR/name).read_text(encoding="utf-8"))
def _validate(value,name,label):
    errors=sorted(Draft202012Validator(_load_schema(name)).iter_errors(value),key=lambda e:list(e.path))
    if errors: raise PublicationError(f"{label} schema invalid: {errors[0].message}")
def _hash(data): return hashlib.sha256(data).hexdigest()
def _identity(prefix,value): return f"sha256:{prefix}:v1:{_hash(canonical_json_bytes(value))}"
def unit_key_from_identity(unit_id: str) -> str:
    match=PUBLICATION_ID.fullmatch(unit_id)
    if not match: raise PublicationError("noncanonical semantic publication identity")
    return match.group(1)

def _validate_unit_key(unit_key: str) -> str:
    if not UNIT_KEY.fullmatch(unit_key): raise CorruptPublication("unsafe unit key")
    return unit_key
def _safe_root(root:Path):
    root=Path(root)
    if root.is_symlink(): raise CorruptPublication("publication root is a symlink")
    root=root.resolve(strict=False)
    root.mkdir(parents=True,exist_ok=True)
    reject_symlink(root,description="publication root")
    units=root/"units"; units.mkdir(exist_ok=True); reject_symlink(units,description="units directory")
    return root,units

def _read_json(path:Path,label:str):
    reject_symlink(path,description=label)
    if not path.is_file(): raise CorruptPublication(f"missing {label}: {path}")
    try:return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc: raise CorruptPublication(f"malformed {label}: {exc}") from exc

def verify_unit(root:Path,unit_key:str)->dict[str,Any]:
    unit_key=_validate_unit_key(unit_key)
    _,units=_safe_root(root); unit=units/unit_key; reject_symlink(unit,description="unit")
    if not unit.is_dir(): raise CorruptPublication("missing immutable unit")
    manifest=_read_json(unit/"manifest.json","manifest")
    _validate(manifest,"accepted-transition-publication.schema.json","manifest")
    if manifest["unitKey"]!=unit_key: raise CorruptPublication("manifest unit key mismatch")
    try: expected_key=unit_key_from_identity(manifest["unitId"])
    except PublicationError as exc: raise CorruptPublication(str(exc)) from exc
    if expected_key!=unit_key: raise CorruptPublication("directory key and semantic identity mismatch")
    for item in manifest["constituents"]:
        rel=item["path"]
        if Path(rel).is_absolute() or ".." in Path(rel).parts: raise CorruptPublication("unsafe constituent path")
        path=unit/rel; reject_symlink(path,description="constituent")
        if not path.is_file(): raise CorruptPublication(f"missing constituent: {rel}")
        data=path.read_bytes()
        if len(data)!=item["size"]: raise CorruptPublication(f"size mismatch: {rel}")
        if _hash(data)!=item["sha256"]: raise CorruptPublication(f"hash mismatch: {rel}")
        if rel.endswith(".json"):
            try:value=json.loads(data)
            except Exception as exc: raise CorruptPublication(f"malformed constituent: {rel}") from exc
            if item.get("schemaFile"): _validate(value,item["schemaFile"],rel)
            if item.get("identityField") and value.get(item["identityField"])!=item.get("identity"):
                raise CorruptPublication(f"constituent identity mismatch: {rel}")
    current=_read_json(unit/"current-state.json","current state")
    return {"manifest":manifest,"currentState":current}

def resolve_current(root:Path)->dict[str,Any]|None:
    root,units=_safe_root(root); current=root/"CURRENT"; reject_symlink(current,description="CURRENT")
    if not current.exists(): return None
    if not current.is_file(): raise CorruptPublication("CURRENT is not a regular file")
    raw=current.read_bytes()
    if raw.endswith(b"\n"):
        raw=raw[:-1]
    if len(raw)!=64 or any(byte not in b"0123456789abcdef" for byte in raw): raise CorruptPublication("noncanonical CURRENT representation")
    try: unit_key=raw.decode("ascii")
    except UnicodeDecodeError as exc: raise CorruptPublication("noncanonical CURRENT representation") from exc
    _validate_unit_key(unit_key)
    verified=verify_unit(root,unit_key)
    return {"unitId":verified["manifest"]["unitId"],"unitKey":unit_key,**verified}

def _bind(inp:PublicationInput):
    acceptance=dict(inp.acceptance)
    _validate(acceptance,"result-acceptance.schema.json","acceptance")
    if "acceptanceId" in acceptance or not acceptance.get("acceptanceDecisionId"): raise PublicationError("acceptanceDecisionId is required; acceptanceId is prohibited")
    if acceptance.get("outcome")!="ACCEPTED" or not acceptance.get("transitionEligible") or acceptance.get("lawfulContinuation")!="PUBLISH_TRANSITION": raise PublicationError("acceptance is not publication-authoritative")
    actual=acceptance.get("controllingIdentities",{})
    unknown=set(actual)-IDENTITY_KEYS
    if unknown: raise PublicationError(f"unknown controlling identities: {sorted(unknown)}")
    if set(actual)!=set(inp.controlling_identities): raise PublicationError("controlling identity bindings differ")
    for key,value in actual.items():
        if inp.controlling_identities[key]!=value: raise PublicationError(f"controlling identity mismatch: {key}")
    if acceptance.get("controllingStateId")!=inp.prior_state.get("stateIdentity"): raise StalePublication("acceptance and supplied prior state differ")
    accepted_receipt_items=acceptance.get("acceptedReceipts",[])
    accepted_receipts={x["id"]:x for x in accepted_receipt_items}
    if len(accepted_receipts)!=len(accepted_receipt_items): raise PublicationError("duplicate accepted receipt identity")
    if set(accepted_receipts)!=set(inp.receipts): raise PublicationError("accepted receipt reconciliation failed")
    if inp.invalidated_receipt_ids: raise PublicationError("receipt invalidation lacks explicit acceptance authority")
    for rid,data in inp.receipts.items():
        record=accepted_receipts[rid]
        try: details=json.loads(record["details"])
        except Exception as exc: raise PublicationError(f"receipt details malformed: {rid}") from exc
        if len(data)!=details.get("byteSize") or _hash(bytes(data))!=details.get("sha256"): raise PublicationError(f"receipt integrity mismatch: {rid}")
        if not record.get("identity"): raise PublicationError(f"receipt identity missing: {rid}")
    accepted_artifact_items=acceptance.get("acceptedArtifacts",[])
    accepted_artifacts={x["id"]:x for x in accepted_artifact_items}
    if len(accepted_artifacts)!=len(accepted_artifact_items): raise PublicationError("duplicate accepted artifact identity")
    if set(accepted_artifacts)!=set(inp.artifacts): raise PublicationError("accepted artifact reconciliation failed")
    for aid,data in inp.artifacts.items():
        record=accepted_artifacts[aid]
        try: details=json.loads(record.get("details","{}"))
        except Exception as exc: raise PublicationError(f"artifact details malformed: {aid}") from exc
        if len(data)!=details.get("byteSize") or _hash(bytes(data))!=details.get("sha256"): raise PublicationError(f"artifact integrity mismatch: {aid}")
        if not record.get("identity"): raise PublicationError(f"artifact identity missing: {aid}")
    return acceptance,accepted_receipts,accepted_artifacts

def _next_state(inp,acceptance,receipts):
    prior=inp.prior_state
    missing=[k for k in PRESERVED_FIELDS if k not in prior]
    if missing: raise PublicationError(f"prior CurrentState fields missing: {missing}")
    state={k:json.loads(json.dumps(prior[k])) for k in PRESERVED_FIELDS}
    history=json.loads(json.dumps(prior.get("acceptedHistory",[])))
    transition={"priorStateIdentity":prior["stateIdentity"],"acceptedBoundaryDescriptorIdentity":acceptance["controllingIdentities"]["boundary"],"acceptedCollaborationResultIdentity":acceptance["collaborationResultId"],"acceptanceReceiptIdentity":acceptance["acceptanceDecisionId"],"satisfiedNormalizedObligationIdentities":list(acceptance.get("satisfiedObligations",[])),"resultingStateIdentity":"PENDING","successorResponsibility":None}
    history.append(transition); state["acceptedHistory"]=history
    state["publication"]={"acceptanceDecisionId":acceptance["acceptanceDecisionId"],"attachedReceiptIds":sorted(receipts),"invalidatedReceiptIds":sorted(inp.invalidated_receipt_ids),"acceptedArtifactIds":sorted(x["id"] for x in acceptance.get("acceptedArtifacts",[]))}
    material=json.loads(json.dumps(state)); material.pop("stateIdentity",None); transition["resultingStateIdentity"]="PENDING"
    state_id=_identity("v1",material).replace("sha256:v1:v1:","sha256:v1:")
    transition["resultingStateIdentity"]=state_id; state["stateIdentity"]=state_id
    return state,transition

def publish_accepted_transition(root:Path,inp:PublicationInput,*,replace_current=write_text_atomic)->PublicationResult:
    root,units=_safe_root(Path(root)); acceptance,receipts,artifacts=_bind(inp)
    authoritative=resolve_current(root)
    if authoritative is None:
        if not inp.bootstrap: raise StalePublication("CURRENT is absent and bootstrap was not authorized")
    elif authoritative["currentState"].get("stateIdentity")!=inp.prior_state.get("stateIdentity"):
        manifest=authoritative["manifest"]
        replay=(manifest.get("acceptanceDecisionId")==acceptance.get("acceptanceDecisionId") and manifest.get("priorStateIdentity")==inp.prior_state.get("stateIdentity"))
        if not replay: raise StalePublication("supplied prior state is not authoritative CURRENT")
    state,transition=_next_state(inp,acceptance,receipts)
    constituents={"acceptance.json":(canonical_json_bytes(acceptance),"result-acceptance.schema.json","acceptanceDecisionId",acceptance["acceptanceDecisionId"]),"accepted-transition.json":(canonical_json_bytes(transition),None,None,None),"current-state.json":(canonical_json_bytes(state),None,"stateIdentity",state["stateIdentity"]),"receipt-ledger.json":(canonical_json_bytes({"attached":sorted(receipts),"invalidated":sorted(inp.invalidated_receipt_ids)}),None,None,None)}
    for rid,data in sorted(inp.receipts.items()): constituents[f"receipts/{rid}"]=(bytes(data),None,None,None)
    for aid,data in sorted(inp.artifacts.items()): constituents[f"artifacts/{aid}"]=(bytes(data),None,None,None)
    records=[]
    for path,(data,schema,field,identity) in constituents.items(): records.append({"path":path,"size":len(data),"sha256":_hash(data),**({"schemaFile":schema} if schema else {}),**({"identityField":field,"identity":identity} if field else {})})
    core={"schema":"collab/accepted-transition-publication/v1","acceptanceDecisionId":acceptance["acceptanceDecisionId"],"priorStateIdentity":inp.prior_state["stateIdentity"],"resultingStateIdentity":state["stateIdentity"],"constituents":records}
    unit_id=_identity("publication",core); unit_key=unit_key_from_identity(unit_id); manifest={**core,"unitId":unit_id,"unitKey":unit_key}
    unit=units/unit_key
    if unit.exists():
        verified=verify_unit(root,unit_key)
        if canonical_json_bytes(verified["manifest"])!=canonical_json_bytes(manifest): raise ConflictingReplay("preexisting unit conflicts")
    else:
        partial=units/(unit_key+".partial")
        if partial.exists(): shutil.rmtree(partial)
        partial.mkdir()
        for path,(data,_,_,_) in constituents.items():
            target=partial/path; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data)
        (partial/"manifest.json").write_bytes(canonical_json_bytes(manifest)); os.replace(partial,unit)
        verify_unit(root,unit_key)
    latest=resolve_current(root)
    if latest and latest["unitId"]==unit_id: return PublicationResult("already-complete",unit_id,unit_key,state["stateIdentity"])
    if latest and latest["currentState"].get("stateIdentity")!=inp.prior_state["stateIdentity"]: raise StalePublication("CURRENT changed before stable replacement")
    replace_current(root/"CURRENT",unit_key+"\n")
    final=resolve_current(root)
    if not final or final["unitId"]!=unit_id or final["unitKey"]!=unit_key: raise CorruptPublication("stable replacement verification failed")
    return PublicationResult("published",unit_id,unit_key,state["stateIdentity"])
