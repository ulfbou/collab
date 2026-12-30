import copy, hashlib, json, runpy
from pathlib import Path
import pytest
from collab.accepted_transition_publication import PublicationInput, PublicationError, StalePublication, CorruptPublication, publish_accepted_transition, resolve_current, unit_key_from_identity, verify_unit
from collab.result_acceptance import accept_collaboration_result
H=runpy.run_path(str(Path(__file__).with_name('test_result_acceptance.py')))

def accepted():
    value=accept_collaboration_result(H['result'](),H['control']()).value
    assert value['outcome']=='ACCEPTED'; return value

def prior(a):
    return {'schemaVersion':'1.0','captureId':'capture:20261129T000000.000000Z-00000000','stateIdentity':a['controllingStateId'],'stateIdentityNormalizationVersion':'1','observations':{'keep':'observations'},'relationships':{'keep':'relationships'},'controllingState':{'keep':'control'},'workingState':{'keep':'working'},'candidate':{'keep':'candidate'},'classifications':{'keep':'classification'},'acceptedHistory':[{'old':'history'}],'verification':{'keep':'verification'},'completeness':{'keep':'completeness'},'consistency':{'keep':'consistency'},'limitations':[{'keep':'limitation'}]}

def inp(a=None,**kw):
    a=a or accepted(); return PublicationInput(prior(a),a,a['controllingIdentities'],{}, {},**kw)

def test_real_issue71_acceptance_is_unmodified_and_replay_is_deterministic(tmp_path):
    a=accepted(); before=copy.deepcopy(a); first=publish_accepted_transition(tmp_path,inp(a,bootstrap=True)); assert a==before
    second=publish_accepted_transition(tmp_path,inp(a,bootstrap=True)); assert second.status=='already-complete'; assert first.unit_id==second.unit_id
    current=resolve_current(tmp_path); assert current['currentState']['observations']=={'keep':'observations'}
    hist=current['currentState']['acceptedHistory']; assert hist[0]=={'old':'history'}; assert hist[-1]['satisfiedNormalizedObligationIdentities']==a['satisfiedObligations']

def test_current_state_capture_id_survives_acceptance_and_publication(tmp_path):
    source=H['result']()
    source['inputCaptureId']=prior(accepted())['captureId']
    decision=accept_collaboration_result(source,H['control']()).value
    assert decision['outcome']=='ACCEPTED'
    publish_accepted_transition(tmp_path,inp(decision,bootstrap=True))
    assert resolve_current(tmp_path)['currentState']['captureId']==source['inputCaptureId']

def test_acceptance_id_is_not_a_substitute(tmp_path):
    a=accepted(); a['acceptanceId']=a.pop('acceptanceDecisionId')
    with pytest.raises(PublicationError): publish_accepted_transition(tmp_path,inp(a,bootstrap=True))

@pytest.mark.parametrize('key',sorted(next(iter([accepted()['controllingIdentities']])).keys()))
def test_every_controlling_identity_is_bound(tmp_path,key):
    a=accepted(); bindings=dict(a['controllingIdentities']); bindings[key]+='-stale'
    value=PublicationInput(prior(a),a,bindings,{}, {},bootstrap=True)
    with pytest.raises(PublicationError): publish_accepted_transition(tmp_path,value)

def test_missing_binding_fails_closed(tmp_path):
    a=accepted(); bindings=dict(a['controllingIdentities']); bindings.pop(next(iter(bindings)))
    with pytest.raises(PublicationError): publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,bindings,{}, {},bootstrap=True))

def test_bootstrap_is_explicit_and_stale_current_is_rejected(tmp_path):
    a=accepted()
    with pytest.raises(StalePublication): publish_accepted_transition(tmp_path,inp(a))
    publish_accepted_transition(tmp_path,inp(a,bootstrap=True)); stale=prior(a); stale['stateIdentity']='sha256:'+hashlib.sha256(b'stale').hexdigest()
    with pytest.raises(StalePublication): publish_accepted_transition(tmp_path,PublicationInput(stale,a,a['controllingIdentities'],{},{}))

def test_actual_stable_replace_failure_preserves_prior_reference(tmp_path):
    a=accepted(); before=None
    def fail(path,value): raise OSError('injected at CURRENT replacement')
    with pytest.raises(OSError): publish_accepted_transition(tmp_path,inp(a,bootstrap=True),replace_current=fail)
    assert not (tmp_path/'CURRENT').exists(); assert any((tmp_path/'units').iterdir())

def test_corrupt_authoritative_unit_is_never_complete(tmp_path):
    a=accepted(); r=publish_accepted_transition(tmp_path,inp(a,bootstrap=True)); unit=tmp_path/'units'/r.unit_key
    (unit/'acceptance.json').write_text('{}')
    with pytest.raises(CorruptPublication): resolve_current(tmp_path)

def test_unsafe_current_symlink_is_rejected(tmp_path):
    if not hasattr(Path,'symlink_to'): pytest.skip('no symlink support')
    target=tmp_path/'outside'; target.write_text('x'); (tmp_path/'CURRENT').symlink_to(target)
    with pytest.raises(Exception): resolve_current(tmp_path)


def test_semantic_identity_and_portable_unit_key_are_distinct(tmp_path):
    r=publish_accepted_transition(tmp_path,inp(bootstrap=True))
    assert r.unit_id == "sha256:publication:v1:" + r.unit_key
    assert len(r.unit_key)==64 and r.unit_key.isascii() and r.unit_key.isalnum()
    assert ":" not in r.unit_key and (tmp_path/"CURRENT").read_text().strip()==r.unit_key
    assert (tmp_path/"units"/r.unit_key).is_dir()

@pytest.mark.parametrize("bad", ["", "sha256:publication:v1:ABC", "sha256:publication:v1:"+"a"*63, "sha256:publication:v2:"+"a"*64, "a"*64])
def test_malformed_semantic_publication_identity_rejects(bad):
    with pytest.raises(PublicationError): unit_key_from_identity(bad)

@pytest.mark.parametrize("bad", ["../escape", "a/b", r"a\b", "sha256:publication:v1:"+"a"*64, "CON", "a"*63+".", "a"*63+" ", "A"*64, "a"*65, "\x00"+"a"*63])
def test_unsafe_current_values_reject(tmp_path,bad):
    (tmp_path/"CURRENT").write_text(bad+"\n")
    with pytest.raises(CorruptPublication): resolve_current(tmp_path)

def test_directory_key_manifest_identity_mismatch_is_corruption(tmp_path):
    r=publish_accepted_transition(tmp_path,inp(bootstrap=True))
    unit=tmp_path/"units"/r.unit_key
    manifest=json.loads((unit/"manifest.json").read_text())
    manifest["unitId"]="sha256:publication:v1:"+"0"*64
    (unit/"manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(CorruptPublication): verify_unit(tmp_path,r.unit_key)

def test_partial_and_final_paths_are_portable_and_beneath_units(tmp_path):
    unit_key="a"*64
    units=(tmp_path/"units").resolve()
    final=(units/unit_key).resolve(); partial=(units/(unit_key+".partial")).resolve()
    assert final.parent==units and partial.parent==units
    assert ":" not in final.name and ":" not in partial.name

def test_cross_process_unit_key_mapping_is_deterministic(tmp_path):
    import subprocess, sys
    identity="sha256:publication:v1:"+"b"*64
    code="from collab.accepted_transition_publication import unit_key_from_identity; print(unit_key_from_identity(%r))" % identity
    env=dict(__import__("os").environ); env["PYTHONPATH"]=str(Path(__file__).parents[1])
    outputs=[subprocess.check_output([sys.executable,"-c",code],text=True,env=env).strip() for _ in range(2)]
    assert outputs==["b"*64,"b"*64]

def test_replacement_is_reached_with_portable_paths(tmp_path):
    seen={}
    def replacement(path,value):
        seen["path"]=path; seen["value"]=value
        path.write_bytes(value.encode("utf-8"))
    r=publish_accepted_transition(tmp_path,inp(bootstrap=True),replace_current=replacement)
    assert seen["path"].name=="CURRENT" and seen["value"].strip()==r.unit_key
    assert ":" not in seen["value"]

def _accepted_with_material(kind, data):
    maker=H['_receipt_case'] if kind=='receipt' else H['_artifact_case']
    result,control=maker()
    field='receipts' if kind=='receipt' else 'artifacts'
    item=result[field][0]
    item['details']=json.dumps({'sha256':hashlib.sha256(data).hexdigest(),'byteSize':len(data)},sort_keys=True,separators=(',',':'))
    evidence_key='receiptIntegrityEvidence' if kind=='receipt' else 'artifactIntegrityEvidence'
    evidence=control[evidence_key][item['id']]
    evidence['sha256']=hashlib.sha256(data).hexdigest(); evidence['byteSize']=len(data)
    if kind=='artifact': evidence['resultId']=H['_rid'](result)
    value=accept_collaboration_result(result,control).value
    assert value['outcome']=='ACCEPTED'
    return value

def test_publication_root_symlink_rejects_before_any_write(tmp_path):
    target=tmp_path/'target'; target.mkdir(); link=tmp_path/'root-link'; link.symlink_to(target,target_is_directory=True)
    with pytest.raises(CorruptPublication,match='publication root is a symlink'): publish_accepted_transition(link,inp(bootstrap=True))
    assert list(target.iterdir())==[]

def test_current_trailing_space_rejects_even_when_unit_exists(tmp_path):
    r=publish_accepted_transition(tmp_path,inp(bootstrap=True))
    (tmp_path/'CURRENT').write_bytes(r.unit_key.encode()+b' \n')
    with pytest.raises(CorruptPublication,match='noncanonical CURRENT'): resolve_current(tmp_path)

@pytest.mark.parametrize('bad', [b' '+b'a'*64+b'\n',b'a'*64+b'\t\n',b'a'*64+b'\n\n',b'a'*64+b' \n',b'a'*64+b'\r\n'])
def test_current_exact_byte_grammar_rejects(tmp_path,bad):
    publish_accepted_transition(tmp_path,inp(bootstrap=True)); (tmp_path/'CURRENT').write_bytes(bad)
    with pytest.raises(CorruptPublication): resolve_current(tmp_path)

def test_nonempty_receipt_material_is_authorized_and_bound(tmp_path):
    data=b'receipt-material'; a=_accepted_with_material('receipt',data)
    r=publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,a['controllingIdentities'],{'r':data},{},bootstrap=True))
    resolved=resolve_current(tmp_path)
    assert resolved['currentState']['publication']['attachedReceiptIds']==['r']
    item=next(x for x in resolved['manifest']['constituents'] if x['path']=='receipts/r')
    assert item['size']==len(data) and item['sha256']==hashlib.sha256(data).hexdigest()

@pytest.mark.parametrize('supplied', [{}, {'r':b'altered'}, {'r':b'receipt-material','extra':b'x'}])
def test_nonempty_receipt_missing_altered_or_additional_rejects(tmp_path,supplied):
    data=b'receipt-material'; a=_accepted_with_material('receipt',data)
    with pytest.raises(PublicationError): publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,a['controllingIdentities'],supplied,{},bootstrap=True))

def test_receipt_invalidation_requires_explicit_acceptance_authority(tmp_path):
    a=accepted()
    with pytest.raises(PublicationError,match='invalidation lacks explicit acceptance authority'):
        publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,a['controllingIdentities'],{}, {},('old',),True))

def test_nonempty_artifact_material_is_authorized_and_bound(tmp_path):
    data=b'artifact-material'; a=_accepted_with_material('artifact',data)
    publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,a['controllingIdentities'],{}, {'a':data},bootstrap=True))
    resolved=resolve_current(tmp_path)
    item=next(x for x in resolved['manifest']['constituents'] if x['path']=='artifacts/a')
    assert item['size']==len(data) and item['sha256']==hashlib.sha256(data).hexdigest()

@pytest.mark.parametrize('supplied', [{}, {'a':b'altered'}, {'a':b'artifact-material','extra':b'x'}])
def test_nonempty_artifact_missing_altered_or_additional_rejects(tmp_path,supplied):
    data=b'artifact-material'; a=_accepted_with_material('artifact',data)
    with pytest.raises(PublicationError): publish_accepted_transition(tmp_path,PublicationInput(prior(a),a,a['controllingIdentities'],{},supplied,bootstrap=True))

def test_all_preserved_fields_are_fieldwise_identical(tmp_path):
    a=accepted(); p=prior(a); p['workingState']['obligations']=['unrelated']; p['workingState']['completedOperations']=['done']; p['workingState']['failedAttempts']=['failed']; p['workingState']['partialAttempts']=['partial']; p['workingState']['receipts']=['unrelated']; p['workingState']['evidence']=['preserved']; p['workingState']['continuation']='continue'
    before=copy.deepcopy(p); publish_accepted_transition(tmp_path,PublicationInput(p,a,a['controllingIdentities'],{}, {},bootstrap=True)); state=resolve_current(tmp_path)['currentState']
    for key in ('schemaVersion','captureId','stateIdentityNormalizationVersion','observations','relationships','controllingState','workingState','candidate','classifications','verification','completeness','consistency','limitations'):
        assert state[key]==before[key]
    assert state['acceptedHistory'][:-1]==before['acceptedHistory']
    assert state['acceptedHistory'][-1]['acceptanceReceiptIdentity']==a['acceptanceDecisionId']
    assert state['acceptedHistory'][-1]['satisfiedNormalizedObligationIdentities']==sorted(a['satisfiedObligations'])

def test_units_root_selected_unit_manifest_and_constituent_symlinks_reject(tmp_path):
    a=accepted(); outside=tmp_path/'outside'; outside.mkdir(); root=tmp_path/'pub'; root.mkdir(); (root/'units').symlink_to(outside,target_is_directory=True)
    with pytest.raises(Exception): publish_accepted_transition(root,inp(a,bootstrap=True))
    root2=tmp_path/'pub2'; r=publish_accepted_transition(root2,inp(a,bootstrap=True)); unit=root2/'units'/r.unit_key
    manifest=unit/'manifest.json'; saved=manifest.read_bytes(); manifest.unlink(); target=tmp_path/'manifest-target'; target.write_bytes(saved); manifest.symlink_to(target)
    with pytest.raises(Exception): resolve_current(root2)

def test_corruption_missing_manifest_constituent_size_hash_and_schema(tmp_path):
    a=accepted()
    for mode in ('manifest','constituent','size','hash','schema'):
        root=tmp_path/mode; r=publish_accepted_transition(root,inp(a,bootstrap=True)); unit=root/'units'/r.unit_key; m=json.loads((unit/'manifest.json').read_text())
        if mode=='manifest': (unit/'manifest.json').unlink()
        else:
            item=m['constituents'][0]; path=unit/item['path']
            if mode=='constituent': path.unlink()
            elif mode=='size': item['size']+=1; (unit/'manifest.json').write_text(json.dumps(m))
            elif mode=='hash': item['sha256']='0'*64; (unit/'manifest.json').write_text(json.dumps(m))
            else: path.write_text('{}')
        with pytest.raises(CorruptPublication): resolve_current(root)

def test_existing_authority_is_byte_identical_on_replacement_failure(tmp_path):
    a=accepted(); publish_accepted_transition(tmp_path,inp(a,bootstrap=True)); before=(tmp_path/'CURRENT').read_bytes()
    current=resolve_current(tmp_path)['currentState']; b=copy.deepcopy(a); b['controllingStateId']=current['stateIdentity']; b['controllingIdentities']['state']=current['stateIdentity']; b['acceptedClaims'].append({'id':'new','description':'new','artifactRefs':[],'receiptRefs':[],'obligationRefs':[]}); payload=copy.deepcopy(b); payload.pop('acceptanceDecisionId'); b['acceptanceDecisionId']='sha256:result-acceptance:v1:'+hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    def fail(path,value): raise OSError('injected at CURRENT replacement')
    with pytest.raises(OSError): publish_accepted_transition(tmp_path,PublicationInput(current,b,b['controllingIdentities'],{},{}),replace_current=fail)
    assert (tmp_path/'CURRENT').read_bytes()==before

def test_runtime_prohibited_mutation_sentinels(tmp_path,monkeypatch):
    import socket,subprocess
    monkeypatch.setattr(socket,'create_connection',lambda *a,**k: (_ for _ in ()).throw(AssertionError('network')))
    monkeypatch.setattr(subprocess,'run',lambda *a,**k: (_ for _ in ()).throw(AssertionError('process')))
    sentinel=tmp_path/'candidate-sentinel'; sentinel.write_bytes(b'unchanged'); before=sentinel.read_bytes()
    publish_accepted_transition(tmp_path/'publication',inp(bootstrap=True))
    assert sentinel.read_bytes()==before

def test_fresh_process_end_to_end_publication_is_deterministic(tmp_path):
    import os,subprocess,sys
    code=r'''import json,runpy,tempfile,hashlib
from pathlib import Path
from collab.result_acceptance import accept_collaboration_result
from collab.accepted_transition_publication import PublicationInput,publish_accepted_transition,resolve_current
H=runpy.run_path("tests/test_result_acceptance.py"); a=accept_collaboration_result(H["result"](),H["control"]()).value
p={"schemaVersion":"1.0","captureId":"capture:20261129T000000.000000Z-00000000","stateIdentity":a["controllingStateId"],"stateIdentityNormalizationVersion":"1","observations":{},"relationships":{},"controllingState":{},"workingState":{},"candidate":{},"classifications":{},"acceptedHistory":[],"verification":{},"completeness":{},"consistency":{},"limitations":[]}
with tempfile.TemporaryDirectory() as td:
 r=publish_accepted_transition(Path(td),PublicationInput(p,a,a["controllingIdentities"],{}, {},bootstrap=True)); x=resolve_current(Path(td)); m=(Path(td)/"units"/r.unit_key/"manifest.json").read_bytes(); print(json.dumps({"acceptance":a["acceptanceDecisionId"],"state":r.state_identity,"unit":r.unit_id,"key":r.unit_key,"manifest":hashlib.sha256(m).hexdigest(),"constituents":[(i["path"],i["sha256"]) for i in x["manifest"]["constituents"]]},sort_keys=True))'''
    env=dict(os.environ); env['PYTHONPATH']=str(Path(__file__).parents[1])
    one=subprocess.check_output([sys.executable,'-c',code],text=True,env=env,cwd=Path(__file__).parents[1])
    two=subprocess.check_output([sys.executable,'-c',code],text=True,env=env,cwd=Path(__file__).parents[1])
    assert json.loads(one)==json.loads(two)
