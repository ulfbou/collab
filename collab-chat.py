#!/usr/bin/env python3
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path, PurePosixPath
from jsonschema import Draft202012Validator
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dx
from collab.accepted_transition_publication import PublicationError, resolve_current
from collab.boundary_contracts import (
    create_boundary_descriptor,
    evaluate_receipt_applicability,
    issue_receipt,
)
from collab.compatibility_profiles import (
    compatibility_profile,
    semantic_kernel_contracts,
    semantic_kernel_files,
)
from collab.development_intent import derive_issue_intent, resolve_authority_set
from collab.obligation_normalization import normalize_obligation_set
from collab.repository_manifest import load_repository_manifest

DECISIONS={"START_EXISTING_ISSUE","REFINE_EXISTING_ISSUE","CREATE_WORK_ITEM","REPAIR_PLANNING_STRUCTURE","USER_DECISION_REQUIRED"}
PUBLICATION_ROOT=Path('.dx/collab/semantic-publication')
PLACEHOLDER=re.compile(r'(?i)\b(?:TODO|TBD|PLACEHOLDER|FIXME)\b')
BRANCH=re.compile(r'^(?:feat|fix|test|docs|refactor|chore|build|ci|perf)/[a-z0-9][a-z0-9._-]*$')
SHA=re.compile(r'^[0-9a-f]{40}$')
REPO=re.compile(r'^[^/\s]+/[^/\s]+$')

class Error(Exception): pass

def gh_command():
    override=os.environ.get('COLLAB_GH_BIN')
    return ('bash',override) if override else ('gh',)

def run(*args,cwd=None,ok=(0,),stdin=None):
    p=subprocess.run(args,cwd=cwd,input=stdin,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode not in ok: raise Error(f"command failed ({p.returncode}): {' '.join(args)}\n{p.stderr.strip()}")
    return p.stdout

def atomic_write(path:Path,data:bytes):
    if path.is_symlink(): raise Error(f"refusing to replace symlink: {path}")
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=path.name+'.tmp.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def jbytes(obj): return (json.dumps(obj,indent=2,ensure_ascii=False,sort_keys=True)+'\n').encode()

def state_tool(root):
    path=root/'collab-state.py'
    return path if path.is_file() and not path.is_symlink() else None

def record_artifact(root,tool,artifact,profile=None,values=None):
    state=state_tool(root)
    if not state: return
    if profile and values is not None:
        run('python3',str(state),'save',profile,'--json',json.dumps(values,separators=(',',':')),cwd=root)
    run_id=run('python3',str(state),'run-id',cwd=root).strip()
    started=str(int(dt.datetime.now(dt.timezone.utc).timestamp()*1_000_000_000))
    head=run('git','rev-parse','HEAD',cwd=root).strip()
    run('python3',str(state),'record','--run-id',run_id,'--tool',tool,'--status','success','--exit-status','0','--started',started,'--start-head',head,'--artifact',str(artifact),cwd=root)

def normalize_text_file(path: Path) -> bytes:
    text = path.read_text(encoding="utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")

def safe_rel(s):
    p=PurePosixPath(s.replace('\\','/'))
    if p.is_absolute() or '..' in p.parts or not p.parts or str(p)=='.' or '\x00' in s: raise Error(f"unsafe repository-relative path: {s}")
    return str(p)

def dx_pack(files:dict[str,bytes],readonly=True):
    try:
        return dx.pack_bytes(files, readonly)
    except dx.DxError as exc:
        raise Error(str(exc)) from exc

def dx_parse(path:Path):
    try:
        _version, files, readonly, _notes = dx.parse_bytes(path.read_bytes())
    except (dx.DxError, OSError) as exc:
        raise Error(str(exc)) from exc
    if not files:
        raise Error('DX package contains no files')
    return files, readonly

def repo_root(): return Path(run('git','rev-parse','--show-toplevel').strip())
def origin_repo(root):
    url=run('git','remote','get-url','origin',cwd=root).strip()
    url=re.sub(r'\.git$','',url)
    for p in ('git@github.com:','https://github.com/','http://github.com/','ssh://git@github.com/'):
        if url.startswith(p): url=url[len(p):]; break
    if not REPO.match(url): raise Error('cannot derive GitHub OWNER/REPO from origin; use --repo')
    return url

def collect_git(root,repo,github,recent_closed,recent_commits=20,relationships=None):
    head=run('git','rev-parse','HEAD',cwd=root).strip()
    if not SHA.match(head): raise Error('repository has no valid HEAD commit; create the initial commit first')
    current=run('git','branch','--show-current',cwd=root).strip()
    default=run('git','symbolic-ref','--quiet','--short','refs/remotes/origin/HEAD',cwd=root,ok=(0,1)).strip()
    default=default.removeprefix('origin/') or current
    status=run('git','status','--porcelain=v1','--untracked-files=all',cwd=root)

    # Deterministic file sorting (Issue 10)
    tracked=run('git','ls-files','-z',cwd=root).split('\0'); tracked=[x for x in tracked if x]
    tracked.sort()

    if not tracked: raise Error('repository has no tracked files; add and commit the tool sources first')
    state={"schemaVersion":"1.0","generatedAt":dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z'),"repository":{"nameWithOwner":repo,"defaultBranch":default,"currentBranch":current,"head":head,"workingTree":"CLEAN" if not status else "DIRTY"},"planning":{"githubAvailable":github,"openIssues":[],"openMilestones":[],"openPullRequests":[],"recentlyMergedPullRequests":[]},"evidence":{"repositoryFiles":"repository-evidence.dx.txt","githubData":"github-evidence.json","collaborationContract":"collaboration-contract.dx.txt"},"relationships":relationships or {"providers":[],"consumers":[]},"recentCommits":run('git','log','-n',str(recent_commits),'--format=%H%x09%cI%x09%s',cwd=root).splitlines(),"repositoryTree":tracked,"requestedOutcome":{"mode":"SELECT_OR_PREPARE_NEXT_WORK","maximumConcurrentSelections":1}}
    ghdata={"repository":repo,"available":github,"errors":[]}
    if github:
        queries={
          'repository':['gh','repo','view',repo,'--json','nameWithOwner,description,url,defaultBranchRef,isPrivate,visibility'],
          'openIssues':['gh','issue','list','--repo',repo,'--state','open','--limit','100','--json','number,title,body,state,labels,milestone,assignees,author,createdAt,updatedAt,url'],
          'openPullRequests':['gh','pr','list','--repo',repo,'--state','open','--limit','100','--json','number,title,body,state,isDraft,baseRefName,headRefName,headRefOid,labels,milestone,mergeable,statusCheckRollup,url'],
          'recentlyMergedPullRequests':['gh','pr','list','--repo',repo,'--state','merged','--limit',str(recent_closed),'--json','number,title,body,baseRefName,headRefName,headRefOid,mergeCommit,mergedAt,labels,milestone,author,url'],
          'labels':['gh','label','list','--repo',repo,'--limit','100','--json','name,color,description'],
          'milestones':['gh','api','--paginate',f'repos/{repo}/milestones?state=open&per_page=100']}
        for k,q in queries.items():
            try:
                res = json.loads(run(*q,cwd=root))
                # Deterministic GitHub data sorting (Issue 10)
                if isinstance(res, list):
                    if k in ('openIssues', 'openPullRequests', 'recentlyMergedPullRequests'):
                        res.sort(key=lambda x: x.get('number', 0))
                    elif k == 'labels':
                        res.sort(key=lambda x: x.get('name', ''))
                    elif k == 'milestones':
                        res.sort(key=lambda x: x.get('title', ''))
                ghdata[k] = res
            except Exception as e: ghdata['errors'].append({"section":k,"error":str(e)})
        state['planning']['openIssues']=ghdata.get('openIssues',[])
        state['planning']['openMilestones']=ghdata.get('milestones',[])
        state['planning']['openPullRequests']=ghdata.get('openPullRequests',[])
        state['planning']['recentlyMergedPullRequests']=ghdata.get('recentlyMergedPullRequests',[])
    return state,ghdata,tracked

def selected_tracked(tracked,includes):
    if not includes: return tracked
    selected=[]
    for raw in includes:
        rel=safe_rel(raw).rstrip('/')
        matches=[x for x in tracked if x==rel or x.startswith(rel+'/')]
        if not matches: raise Error(f'included path is not a tracked file or directory: {raw}')
        for item in matches:
            if item not in selected: selected.append(item)
    return selected

def repo_evidence(root,tracked,max_bytes,excludes,includes=None):
    files={}
    for rel in selected_tracked(tracked,includes or []):
        p=root/rel
        if any(rel==x or rel.startswith(x.rstrip('/')+'/') for x in excludes): continue
        if not p.is_file() or p.is_symlink(): continue
        data=p.read_bytes()
        if len(data)>max_bytes or b'\x00' in data:
            files[f'metadata/{rel}.json']=jbytes({"path":rel,"size":len(data),"sha256":hashlib.sha256(data).hexdigest(),"omitted":True})
            continue
        try: data.decode('utf-8')
        except UnicodeDecodeError:
            files[f'metadata/{rel}.json']=jbytes({"path":rel,"size":len(data),"sha256":hashlib.sha256(data).hexdigest(),"omitted":True}); continue
        normalized = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
        files["repository/" + rel] = normalized if not normalized or normalized.endswith(b"\n") else normalized + b"\n"
    return dx_pack(files,True)

LEAD='''# Lead Developer Instructions\n\nThis legacy Lead presentation is the `SELECT_INCREMENT` compatibility profile. The Current State Record, Development Intent, AuthoritySet, ObligationSet, Boundary Descriptor, Receipts, Collaboration Results, and Result Acceptance contracts in this package are primary. The profile and legacy selection artifacts own no workflow state. Validation of the legacy selection package is a handoff check, not Result Acceptance. Use `repository-state.json` only as the documented compatibility projection of `current-state.json`; report missing semantic inputs instead of inventing them. For an implementation handoff, return the issue observation, Development Intent, resolved AuthoritySet, obligation source material and normalized ObligationSet, one pending Boundary Descriptor, and all applicable Receipts with the legacy files. Preserve the existing `LEAD DECISION` heading and `lead-selection.dx.txt` return interface as compatibility adapters.\n'''
WORKFLOW='''# Conversation Workflow (Legacy Compatibility Adapter)\n\nThe user remains the local operator and courier. Preserve the existing Lead decisions, return filenames, first heading, and `nextConversation` values as compatibility interfaces. The legacy `accepted-selection.dx.txt` filename and selection profile `acceptedAt` timestamp record handoff validation only; they do not represent Result Acceptance or an accepted State Transition, or advance Current State. These role-specific shapes are adapters only: the semantic-kernel contracts and Result Acceptance remain authoritative, and neither Lead nor Senior profiles own workflow state. The user must receive exact next actions and the workflow stops at the existing boundary.\n'''
KICK='''# Lead Developer Chat Bootstrap\n\nTreat this DX document as a virtual read-only workspace. `current-state.json` is the semantic state record; `repository-state.json` is retained only as its compatibility projection. A durable publication is resolved from `.dx/collab/semantic-publication/CURRENT` when present. Always return `fresh-current-state-capture.json` as hosted-issue evidence; when `stateSource` is `accepted-publication`, it contains separate new observations and must not replace the published Current State or its accepted history. Without a publication, it records the same fresh capture represented by `current-state.json`. The compatibility-profile manifest identifies the `SELECT_INCREMENT` action and primary contracts. Read the embedded semantic-kernel contracts and evidence before deciding. Preserve the existing Lead return package only as an adapter, and do not infer missing state or acceptance.\n'''
SENIOR='''# Senior Developer Instructions\n\nThis legacy Senior presentation is the `CONTINUE_CANDIDATE` compatibility profile. Continue only the candidate and pending Boundary Descriptor bound to the Current State, Development Intent, AuthoritySet, ObligationSet, and applicable Receipts in this package. Preserve receipt applicability and acceptance requirements. The Lead brief and legacy selection are adapter inputs, not authority to replace those semantic records. Produce complete files and exact runnable commands with no placeholders. Use existing Collab tools and take the shortest safe path through one `collab-delivery-run.sh` cycle. Return the exact files for Lead assessment and stop before PR creation. Return a Collaboration Result for Result Acceptance; never claim that legacy package validation, the profile, a receipt, or the result itself advances durable state. Preserve the existing Senior chat and delivery interfaces as compatibility adapters.\n'''
LEGACY_SENIOR='''# Senior Developer Instructions\n\nTreat the accepted Lead delivery brief as the fixed PR boundary. Produce complete files with no placeholders and exact runnable commands. Use existing collab tools instead of recreating coordinator phases. Take the shortest safe path through one `collab-delivery-run.sh` cycle. Return exact files for Lead assessment and stop before PR creation.\n'''

def start(args):
    root=repo_root(); repo=args.repo or origin_repo(root)
    github=False
    if not args.no_github:
        try: run(*gh_command(),'auth','status',cwd=root); github=True
        except Exception: github=False
    relationships={"providers":[],"consumers":[]}
    if args.consumer_root:
        croot=(root/args.consumer_root).resolve()
        if not croot.is_dir(): raise Error(f"consumer root not found: {args.consumer_root}")
        relationships["consumers"].append({"repository":origin_repo(croot),"root":os.path.relpath(croot,root).replace(os.sep,"/")})
    state,ghdata,tracked,current_state=collect_git(root,repo,github,args.recent_closed,args.recent_commits,relationships)
    out=Path(args.out); out=out if out.is_absolute() else root/out
    planned=[str(out),f'{len(tracked)} tracked files',f'GitHub evidence: {"available" if github else "unavailable"}']
    if args.dry_run:
        print('Would generate one Lead chat package:'); print('\n'.join('- '+x for x in planned)); return
    fresh_state=current_state
    fresh_repository_state=_evidence_module().repository_state(fresh_state)
    current_state,fresh_capture=current_state_for_handoff(root,fresh_state)
    state=_evidence_module().repository_state(current_state)
    contract=b''
    candidate=root/'.dx/collab.dx.txt'
    if candidate.is_file() and not candidate.is_symlink():
        contract = candidate.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    else:
        contract = dx_pack({"workflow.md": WORKFLOW.encode()}, True)
    repo_dx=repo_evidence(root,tracked,args.max_file_bytes,args.exclude,args.include)
    profile=compatibility_profile("legacy-lead-selection")
    profile["semanticKernelContracts"]=semantic_kernel_contracts()
    output_contract={"schemaVersion":"1.0","requiredFirstHeading":"LEAD DECISION","decisions":sorted(DECISIONS),"returnPackage":"lead-selection.dx.txt","implementationFiles":["selection.json","decision.md","delivery-brief.md","senior-kickstart.md","required-evidence.json","current-state.json","fresh-current-state-capture.json","issue-observation.json","development-intent.json","authority-set.json","obligation-source-material.json","obligation-set.json","boundary-descriptor.json","receipts.json"],"planningFiles":["selection.json","decision.md","planning-change.md"]}
    package_names=["kickstart.md","lead-developer.md","workflow.md","compatibility-profile.json","current-state.json","repository-state.json","repository-evidence.dx.txt","github-evidence.json","collaboration-contract.dx.txt","semantic-kernel-contracts.dx.txt","output-contract.json"]
    package_names.append("fresh-current-state-capture.json")
    lead_fresh_capture=fresh_capture if fresh_capture is not None else fresh_state
    manifest={"schemaVersion":"1.0","packageType":"LEAD_CHAT_START","compatibilityProfile":profile["profileId"],"repository":repo,"evidenceHead":fresh_repository_state['repository']['head'],"stateIdentity":current_state['stateIdentity'],"captureId":current_state['captureId'],"freshCaptureId":lead_fresh_capture['captureId'],"stateSource":"accepted-publication" if fresh_capture is not None else "fresh-capture","files":package_names}
    package_files={"manifest.json":jbytes(manifest),"kickstart.md":KICK.encode(),"lead-developer.md":LEAD.encode(),"workflow.md":WORKFLOW.encode(),"compatibility-profile.json":jbytes(profile),"current-state.json":jbytes(current_state),"repository-state.json":jbytes(state),"repository-evidence.dx.txt":repo_dx,"github-evidence.json":jbytes(ghdata),"collaboration-contract.dx.txt":contract,"semantic-kernel-contracts.dx.txt":dx_pack(semantic_kernel_files(Path(__file__).resolve().parent),True),"output-contract.json":jbytes(output_contract)}
    package_files["fresh-current-state-capture.json"]=jbytes(lead_fresh_capture)
    package=dx_pack(package_files,True)
    atomic_write(out,package)
    record_artifact(root,'chat-start',out,'conversation',{'packageType':'LEAD_CHAT_START','artifact':str(out.relative_to(root)),'evidenceHead':state['repository']['head']})
    print('=== LEAD CHAT READY ==='); print(f'Upload: {out}'); print('Send exactly: Start.'); print(f'SHA-256: {hashlib.sha256(package).hexdigest()}')

def exact_keys(o,keys,where):
    if set(o)!=set(keys): raise Error(f'{where} fields differ; expected {sorted(keys)}, got {sorted(o)}')
def strings(v,name,nonempty=True):
    if not isinstance(v,list) or any(not isinstance(x,str) or (nonempty and not x.strip()) for x in v): raise Error(f'{name} must be an array of non-empty strings')
    for x in v:
        if PLACEHOLDER.search(x): raise Error(f'{name} contains placeholder text')

def require_text(value,name):
    if not isinstance(value,str) or not value.strip() or PLACEHOLDER.search(value): raise Error(f'{name} is empty or contains placeholder text')

def validate_selection(o,repo,head):
    exact_keys(o,{'schemaVersion','decision','repository','evidenceHead','summary','nextConversation','details'},'selection')
    if o['schemaVersion']!='1.0' or o['decision'] not in DECISIONS: raise Error('unsupported selection schema or decision')
    if o['repository']!=repo: raise Error(f"selection repository {o['repository']} differs from {repo}")
    if not SHA.match(o['evidenceHead']): raise Error('evidenceHead must be a 40-character lowercase SHA')
    if o['evidenceHead']!=head: raise Error(f"selection is stale: evidence HEAD {o['evidenceHead']} differs from current HEAD {head}")
    require_text(o['summary'],'summary')
    if not isinstance(o['details'],dict): raise Error('details must be an object')
    d=o['details']; decision=o['decision']
    if decision=='START_EXISTING_ISSUE':
        exact_keys(d,{'issue','work','pr','verification'},'details')
        exact_keys(d['issue'],{'number','title'},'issue'); exact_keys(d['work'],{'objective','nonGoals','allowedPaths'},'work'); exact_keys(d['pr'],{'branch','title'},'pr'); exact_keys(d['verification'],{'focusedTests','providerSolution','requiredConsumers'},'verification')
        if not isinstance(d['issue']['number'],int) or isinstance(d['issue']['number'],bool) or d['issue']['number']<1: raise Error('issue.number must be positive integer')
        require_text(d['issue']['title'],'issue.title'); require_text(d['work']['objective'],'work.objective'); require_text(d['pr']['title'],'pr.title')
        if not BRANCH.match(d['pr']['branch']) or re.search(r'(?:^|[-_/])\d+(?:$|[-_/])',d['pr']['branch']): raise Error('PR branch must use generic type/scope form without an issue number')
        strings(d['work']['nonGoals'],'work.nonGoals'); strings(d['work']['allowedPaths'],'work.allowedPaths')
        if not d['work']['allowedPaths']: raise Error('work.allowedPaths must not be empty')
        for value in d['work']['allowedPaths']: safe_rel(value)
        strings(d['verification']['focusedTests'],'verification.focusedTests',False)
        for value in d['verification']['focusedTests']: safe_rel(value)
        if not isinstance(d['verification']['providerSolution'],str): raise Error('verification.providerSolution must be string')
        consumers=d['verification']['requiredConsumers']
        if not isinstance(consumers,list): raise Error('verification.requiredConsumers must be array')
        for i,c in enumerate(consumers):
            exact_keys(c,{'repository','root','solution'},f'requiredConsumers[{i}]')
            if not REPO.match(c['repository']): raise Error('consumer repository is invalid')
            safe_rel(c['root']); safe_rel(c['solution'])
        if o['nextConversation']!='SENIOR': raise Error('implementation decision must set nextConversation to SENIOR')
    elif decision=='REFINE_EXISTING_ISSUE':
        exact_keys(d,{'issue','title','body','acceptanceCriteria','dependencies','labels','milestone','reasonToWait'},'details'); exact_keys(d['issue'],{'number','title'},'issue')
        if not isinstance(d['issue']['number'],int) or isinstance(d['issue']['number'],bool) or d['issue']['number']<1: raise Error('issue.number must be positive integer')
        for key in ('title','body','reasonToWait'): require_text(d[key],f'details.{key}')
        for key in ('acceptanceCriteria','dependencies','labels'): strings(d[key],f'details.{key}',key!='labels')
        if not isinstance(d['milestone'],str) or o['nextConversation']!='LEAD': raise Error('invalid refinement continuation')
    elif decision=='CREATE_WORK_ITEM':
        exact_keys(d,{'title','body','acceptanceCriteria','dependencies','labels','milestone','nonGoals','expectedPrBoundary'},'details')
        for key in ('title','body','expectedPrBoundary'): require_text(d[key],f'details.{key}')
        for key in ('acceptanceCriteria','dependencies','labels','nonGoals'): strings(d[key],f'details.{key}',key!='labels')
        if not isinstance(d['milestone'],str) or o['nextConversation']!='LEAD': raise Error('invalid work-item continuation')
    elif decision=='REPAIR_PLANNING_STRUCTURE':
        exact_keys(d,{'title','body','changes'},'details'); require_text(d['title'],'details.title'); require_text(d['body'],'details.body'); strings(d['changes'],'details.changes')
        if o['nextConversation']!='LEAD': raise Error('planning repair must continue to LEAD')
    else:
        exact_keys(d,{'question','whyUnresolved','options','recommendation'},'details')
        for key in ('question','whyUnresolved','recommendation'): require_text(d[key],f'details.{key}')
        if not isinstance(d['options'],list) or len(d['options'])<2: raise Error('details.options requires at least two options')
        for i,opt in enumerate(d['options']):
            exact_keys(opt,{'name','consequences'},f'options[{i}]'); require_text(opt['name'],f'options[{i}].name'); strings(opt['consequences'],f'options[{i}].consequences')
        if o['nextConversation']!='NONE': raise Error('user decision must set nextConversation to NONE')

def current_state_for_handoff(root,fresh_state,source_state=None,source_capture=None):
    publication=root/PUBLICATION_ROOT
    current=publication/'CURRENT'
    if not current.exists() and not current.is_symlink():
        if source_state is None:
            return fresh_state, None
        validate_current_state_capture(source_state,'current-state.json')
        if source_capture is not None:
            validate_current_state_capture(source_capture,'fresh-current-state-capture.json')
            _validate_initial_capture(source_state,source_capture,fresh_state)
        else:
            _validate_initial_capture(source_state,source_state,fresh_state)
        return fresh_state, None
    try:
        resolved=resolve_current(publication)
    except PublicationError as exc:
        raise Error(f'durable Current State publication is invalid: {exc}') from exc
    if resolved is None:
        if source_state is None:
            return fresh_state, None
        validate_current_state_capture(source_state,'current-state.json')
        if source_capture is not None:
            validate_current_state_capture(source_capture,'fresh-current-state-capture.json')
            _validate_initial_capture(source_state,source_capture,fresh_state)
        else:
            _validate_initial_capture(source_state,source_state,fresh_state)
        return fresh_state, None
    if source_state is not None and source_state!=resolved['currentState']:
        raise Error('Lead Current State differs from the durable CURRENT publication')
    if source_capture is not None:
        validate_current_state_capture(source_capture,'fresh-current-state-capture.json')
        validate_current_state_capture(fresh_state,'later handoff fresh-current-state-capture.json')
        original_identity=source_state.get('observations',{}).get('repository',{}).get('nameWithOwner')
        original_head=source_state.get('observations',{}).get('git',{}).get('head')
        for label,value in (
            ('original Lead capture',source_capture),
            ('later handoff fresh capture',fresh_state),
        ):
            identity=value.get('observations',{}).get('repository',{}).get('nameWithOwner')
            if identity is None or identity!=original_identity:
                raise Error(f'{label} repository identity differs')
            head=value.get('observations',{}).get('git',{}).get('head')
            if head is None or head!=original_head:
                raise Error(f'{label} repository HEAD differs')
        if source_capture.get('captureId')==fresh_state.get('captureId'):
            raise Error('later handoff is not a separate fresh capture')
    return resolved['currentState'], fresh_state

def _validate_initial_capture(source_state,source_capture,fresh_state):
    states=(('Lead current-state.json',source_state),('Lead fresh-current-state-capture.json',source_capture),('local fresh capture',fresh_state))
    for label,value in states:
        if '\r' in str(value.get('captureId','')) or '\n' in str(value.get('captureId','')):
            raise Error(f'invalid newline-terminated capture identity in {label}')
        identity=value.get('observations',{}).get('repository',{}).get('nameWithOwner')
        if identity is None:
            raise Error(f'initial state mismatch: {label} has no repository identity')
        if identity != source_state.get('observations',{}).get('repository',{}).get('nameWithOwner'):
            raise Error(f'initial state mismatch: repository identity differs in {label}')
        head=value.get('observations',{}).get('git',{}).get('head')
        if head is None:
            raise Error(f'initial state mismatch: {label} has no repository HEAD')
        if head != source_state.get('observations',{}).get('git',{}).get('head'):
            raise Error(f'initial state mismatch: repository HEAD differs in {label}')
    if source_state.get('captureId') != source_capture.get('captureId'):
        raise Error('initial state mismatch: Lead Current State and fresh capture IDs differ')
    if source_state.get('stateIdentity') != source_capture.get('stateIdentity'):
        raise Error('initial state mismatch: Lead Current State and fresh capture observations differ')
    if source_state.get('stateIdentity') != fresh_state.get('stateIdentity'):
        raise Error('initial fresh-state mismatch: local observations materially differ from the Lead capture')

def validate_current_state_capture(value,name):
    _json_contract({name:jbytes(value)},name,'current-state.schema.json')
    expected=_evidence_module().current_state_identity(value)
    if value.get('stateIdentity')!=expected:
        raise Error(f'{name} stateIdentity does not match its observed content')

def validate_lead_start_manifest(files,repo,head,source_state,evidence_state):
    if 'manifest.json' not in files:
        return
    manifest=_json_contract(files,'manifest.json','chat-start-manifest.schema.json')
    if manifest.get('packageType')!='LEAD_CHAT_START':
        raise Error('manifest.json is not a Lead chat-start manifest')
    if manifest.get('repository')!=repo or manifest.get('evidenceHead')!=head:
        raise Error('Lead manifest repository identity or evidence HEAD differs from the current handoff')
    if (
        manifest.get('stateIdentity')!=source_state.get('stateIdentity')
        or manifest.get('captureId')!=source_state.get('captureId')
        or manifest.get('freshCaptureId')!=evidence_state.get('captureId')
    ):
        raise Error('Lead manifest does not bind current-state.json and fresh-current-state-capture.json')
    if not {'current-state.json','fresh-current-state-capture.json'} <= set(manifest.get('files',[])):
        raise Error('Lead manifest does not list both bound Current State captures')

def _json_contract(files,name,schema_name):
    try:
        value=json.loads(files[name])
    except Exception as exc:
        raise Error(f'invalid {name}: {exc}') from exc
    schema=json.loads((Path(__file__).resolve().parent/'schemas'/schema_name).read_text(encoding='utf-8'))
    errors=sorted(Draft202012Validator(schema).iter_errors(value),key=lambda error:list(error.path))
    if errors:
        raise Error(f'{name} violates {schema_name}: {errors[0].message}')
    return value

def _issue_projection(issue,repo):
    labels=issue.get('labels',[])
    if not isinstance(labels,list):
        return None
    normalized_labels=[]
    for label in labels:
        name=label.get('name') if isinstance(label,dict) else label
        if not isinstance(name,str):
            return None
        normalized_labels.append(name)
    milestone=issue.get('milestone')
    if isinstance(milestone,dict):
        milestone={key:milestone.get(key) for key in ('number','title')}
    elif milestone is not None:
        return None
    return {
        'repository':repo,
        'number':issue.get('number'),
        'title':issue.get('title'),
        'body':issue.get('body'),
        'state':issue.get('state'),
        'labels':sorted(set(normalized_labels)),
        'milestone':milestone,
    }

def validate_issue_source(issue,repo,source_state):
    hosted=source_state.get('observations',{}).get('hostedState',{})
    if not hosted.get('available') or hosted.get('repository')!=repo:
        raise Error(f'issue observation has no available hosted-state source in the Lead capture: {hosted.get("errors", [])}')
    query_status=hosted.get('queryStatus',{})
    candidates=[]
    selected=hosted.get('selectedIssue')
    if isinstance(selected,dict):
        candidates.append(selected)
    data=hosted.get('data',{})
    if isinstance(data,dict) and isinstance(data.get('openIssues'),list):
        candidates.extend(item for item in data['openIssues'] if isinstance(item,dict))
    if query_status.get('openIssues')!='ok' and query_status.get('selectedIssue')!='ok':
        raise Error('Lead capture has no successful hosted issue query')
    expected=_issue_projection(issue,repo)
    if expected is None or not any(_issue_projection(candidate,repo)==expected for candidate in candidates):
        raise Error('issue observation does not match hosted issue evidence in the Lead capture')

def validate_semantic_continuity(files,repo,selection,current_state,root,source_state):
    intent=_json_contract(files,'development-intent.json','development-intent.schema.json')
    authority=_json_contract(files,'authority-set.json','authority-set.schema.json')
    obligation=_json_contract(files,'obligation-set.json','obligation-set.schema.json')
    boundary=_json_contract(files,'boundary-descriptor.json','boundary-descriptor.schema.json')
    try:
        issue=json.loads(files['issue-observation.json'])
        obligation_sources=json.loads(files['obligation-source-material.json'])
        receipt_values=json.loads(files['receipts.json'])
    except Exception as exc:
        raise Error(f'invalid semantic continuity input: {exc}') from exc
    if not isinstance(issue,dict) or not isinstance(obligation_sources,list):
        raise Error('issue-observation.json must be an object and obligation-source-material.json an array')
    details=selection['details']
    if (
        issue.get('repository')!=repo
        or issue.get('number')!=details['issue']['number']
        or issue.get('title')!=details['issue']['title']
        or issue.get('state')!='OPEN'
    ):
        raise Error('issue observation differs from the selected open issue')
    evidence_state=_json_contract(files,'fresh-current-state-capture.json','current-state.schema.json')
    validate_current_state_capture(evidence_state,'fresh-current-state-capture.json')
    validate_issue_source(issue,repo,evidence_state)
    if authority['repository']!=repo or authority['status']!='resolved':
        raise Error('AuthoritySet is not resolved for the selected repository')
    declarations=authority['declaredAuthorities']
    explicit=[
        {key:value for key,value in item.items() if key!='source'}
        for item in declarations if item.get('source')=='explicit-document'
    ]
    required_ids=[]
    for item in authority['absentDeclarations']:
        authority_id=item.get('authorityId')
        if not isinstance(authority_id,str) or not authority_id:
            raise Error('AuthoritySet has an unbound absent-authority declaration')
        required_ids.append(authority_id)
    observed_documents={}
    for item in authority['provenance']:
        if not isinstance(item,dict):
            raise Error('AuthoritySet provenance entries must be objects')
        if item.get('kind')=='observed-authority-content':
            path=item.get('path')
            content_identity=item.get('contentIdentity')
            if not isinstance(path,str) or not isinstance(content_identity,str):
                raise Error('AuthoritySet has incomplete authority-content provenance')
            observed_documents[path]={'contentIdentity':content_identity}
    recomputed_authority=resolve_authority_set(
        repository=repo,
        repository_root=root,
        required_authority_ids=required_ids,
        manifest_result=load_repository_manifest(root),
        document_declarations=explicit,
        observed_documents=observed_documents,
    )
    if not recomputed_authority.valid or recomputed_authority.value!=authority:
        raise Error('AuthoritySet does not match the repository manifest and current authority content')
    recomputed_intent=derive_issue_intent(issue,authority_set=authority)
    if not recomputed_intent.valid or recomputed_intent.value!=intent:
        raise Error('Development Intent does not match the issue observation and AuthoritySet')
    if intent['authoritySetId']!=authority['authoritySetId']:
        raise Error('Development Intent and AuthoritySet identities differ')
    recomputed_obligation=normalize_obligation_set(intent,authority,obligation_sources)
    if not recomputed_obligation.valid or recomputed_obligation.value!=obligation:
        raise Error('ObligationSet does not match its Development Intent, AuthoritySet, and source material')
    identities=boundary['identities']
    expected={
        'state':current_state['stateIdentity'],
        'intent':intent['intentId'],
        'authority':authority['authoritySetId'],
        'obligation':obligation['obligationSetId'],
    }
    if any(identities.get(key)!=value for key,value in expected.items()):
        raise Error('pending Boundary Descriptor does not continue the current semantic identities')
    if (
        boundary['responsibility']!='IMPLEMENT_CANDIDATE'
        or boundary['scope']!=sorted(set(details['work']['allowedPaths']))
    ):
        raise Error('pending Boundary Descriptor does not preserve the selected implementation responsibility and scope')
    rebuilt_boundary=create_boundary_descriptor(
        responsibility=boundary['responsibility'],
        scope=boundary['scope'],
        identities=identities,
        limitations=boundary['limitations'],
    )
    if not rebuilt_boundary.valid or rebuilt_boundary.value!=boundary:
        raise Error('Boundary Descriptor is not a canonical pending boundary')
    if not isinstance(receipt_values,dict) or set(receipt_values)!={'receipts'} or not isinstance(receipt_values['receipts'],list):
        raise Error('receipts.json must contain exactly a receipts array')
    receipts=receipt_values['receipts']
    for index,receipt in enumerate(receipts):
        errors=sorted(Draft202012Validator(json.loads((Path(__file__).resolve().parent/'schemas/receipt.schema.json').read_text(encoding='utf-8'))).iter_errors(receipt),key=lambda error:list(error.path))
        if errors:
            raise Error(f'receipts.json item {index} violates receipt.schema.json: {errors[0].message}')
        if receipt.get('applicability')!=identities:
            raise Error(f'receipt {receipt.get("receiptId")} is not bound to the pending boundary identities')
        rebuilt=issue_receipt(
            boundary,
            candidate_identity=receipt['candidateIdentity'],
            mutation_identity=receipt['mutationIdentity'],
            completion_identity=receipt['completionIdentity'],
            evidence_identities=receipt['evidenceIdentities'],
            limitations=receipt['limitations'],
        )
        if not rebuilt.valid or rebuilt.value!=receipt:
            raise Error(f'receipt {receipt.get("receiptId")} is not canonical immutable evidence')
        applicable=evaluate_receipt_applicability(
            receipt,
            boundary=boundary,
            candidate_identity=identities['subject'],
            configuration_identity=identities['configuration'],
            validator_identity=identities['validator'],
        )
        if not applicable.valid or not applicable.value['applicable']:
            raise Error(f'receipt {receipt.get("receiptId")} is stale or inapplicable')
    return intent,authority,obligation,boundary,receipts,evidence_state

def accept(args):
    root=repo_root(); repo=origin_repo(root); head=run('git','rev-parse','HEAD',cwd=root).strip(); path=Path(args.package)
    if path.is_symlink() or not path.is_file(): raise Error(f'selection package is missing or unsafe: {path}')
    files,ro=dx_parse(path)
    for req in ('selection.json','decision.md'):
        if req not in files: raise Error(f'missing required return file: {req}')
    try: selection=json.loads(files['selection.json'])
    except Exception as e: raise Error(f'invalid selection.json: {e}')
    validate_selection(selection,repo,head)
    decision=selection['decision']
    semantic_names=('current-state.json','fresh-current-state-capture.json','issue-observation.json','development-intent.json','authority-set.json','obligation-source-material.json','obligation-set.json','boundary-descriptor.json','receipts.json')
    semantic_present=[name for name in semantic_names if name in files]
    legacy_semantic_package=False
    complete_semantic_package=False
    if decision=='START_EXISTING_ISSUE':
        needed=('delivery-brief.md','senior-kickstart.md','required-evidence.json')
        if not semantic_present:
            legacy_semantic_package=True
        elif len(semantic_present)!=len(semantic_names):
            missing=[name for name in semantic_names if name not in files]
            raise Error('incomplete semantic continuation package; missing: '+', '.join(missing))
        else:
            complete_semantic_package=True
        if 'manifest.json' in files:
            for name in ('current-state.json','fresh-current-state-capture.json'):
                if name not in files:
                    raise Error(f'manifest.json is present but its bound {name} is missing')
            manifest_state=_json_contract(files,'current-state.json','current-state.schema.json')
            manifest_capture=_json_contract(files,'fresh-current-state-capture.json','current-state.schema.json')
            validate_current_state_capture(manifest_capture,'fresh-current-state-capture.json')
            validate_lead_start_manifest(files,repo,head,manifest_state,manifest_capture)
    elif decision in {'REFINE_EXISTING_ISSUE','CREATE_WORK_ITEM','REPAIR_PLANNING_STRUCTURE'}: needed=('planning-change.md',)
    else: needed=()
    for req in needed:
        if req not in files: raise Error(f'missing required return file: {req}')
        if PLACEHOLDER.search(files[req].decode('utf-8')): raise Error(f'{req} contains placeholder text')
    if decision=='START_EXISTING_ISSUE':
        try: required=json.loads(files['required-evidence.json'])
        except Exception as e: raise Error(f'invalid required-evidence.json: {e}')
        if not isinstance(required,dict) or set(required)!={'files'}: raise Error('required-evidence.json must contain exactly a files array')
        strings(required['files'],'required-evidence.files')
        for value in required['files']: safe_rel(value)
        github_available=False
        try: run(*gh_command(),'auth','status',cwd=root); github_available=True
        except (FileNotFoundError,Error): pass
        if github_available and (complete_semantic_package or legacy_semantic_package):
            try: issue=json.loads(run(*gh_command(),'issue','view',str(selection['details']['issue']['number']),'--repo',repo,'--json','number,title,body,state,labels,milestone',cwd=root))
            except Exception as e: raise Error(f'selected issue cannot be verified: {e}')
            if issue.get('state')!='OPEN': raise Error(f"selected issue #{issue.get('number')} is not open")
            if issue.get('title')!=selection['details']['issue']['title']: raise Error('selected issue title differs from current GitHub state')
            if complete_semantic_package:
                observed={'repository':repo,**issue}
                supplied=json.loads(files['issue-observation.json'])
                if observed!=supplied: raise Error('issue observation differs from current GitHub state')
    fresh_state=None
    semantic=None
    if decision=='START_EXISTING_ISSUE' and complete_semantic_package:
        _state,ghdata,tracked,fresh_state=collect_git(root,repo,False,20,20)
        source_state=_json_contract(files,'current-state.json','current-state.schema.json')
        source_capture=_json_contract(files,'fresh-current-state-capture.json','current-state.schema.json')
        validate_current_state_capture(source_capture,'fresh-current-state-capture.json')
        validate_lead_start_manifest(files,repo,head,source_state,source_capture)
        current_state,fresh_capture=current_state_for_handoff(root,fresh_state,source_state,source_capture)
        semantic=validate_semantic_continuity(files,repo,selection,current_state,root,source_state)
    if args.dry_run:
        print(f'VALID: {decision}')
        print('No files or profiles were written.'); return
    senior=None
    if decision=='START_EXISTING_ISSUE' and complete_semantic_package:
        state=_evidence_module().repository_state(current_state)
        intent,authority,obligation,boundary,receipts,lead_evidence_state=semantic
        profile=compatibility_profile("legacy-senior-implementation")
        profile["semanticKernelContracts"]=semantic_kernel_contracts()
        manifest={"schemaVersion":"1.0","packageType":"SENIOR_CHAT_START","compatibilityProfile":profile["profileId"],"repository":repo,"evidenceHead":head,"stateIdentity":current_state["stateIdentity"],"captureId":current_state["captureId"],"stateSource":"accepted-publication" if fresh_capture is not None else "fresh-capture","boundaryId":boundary["boundaryId"],"intentId":intent["intentId"],"authoritySetId":authority["authoritySetId"],"obligationSetId":obligation["obligationSetId"],"decision":decision}
        senior_files={"manifest.json":jbytes(manifest),"compatibility-profile.json":jbytes(profile),"current-state.json":jbytes(current_state),"lead-current-state-capture.json":jbytes(lead_evidence_state),"semantic-kernel-contracts.dx.txt":dx_pack(semantic_kernel_files(Path(__file__).resolve().parent),True),"kickstart.md":files['senior-kickstart.md'],"senior-developer.md":SENIOR.encode(),"delivery-brief.md":files['delivery-brief.md'],"selection.json":files['selection.json'],"repository-state.json":jbytes(state),"repository-evidence.dx.txt":repo_evidence(root,tracked,262144,[]),"collaboration-contract.dx.txt":normalize_text_file(root/'.dx/collab.dx.txt') if (root/'.dx/collab.dx.txt').is_file() else dx_pack({"workflow.md":WORKFLOW.encode()},True),"issue-observation.json":files['issue-observation.json'],"development-intent.json":jbytes(intent),"authority-set.json":jbytes(authority),"obligation-source-material.json":files['obligation-source-material.json'],"obligation-set.json":jbytes(obligation),"boundary-descriptor.json":jbytes(boundary),"receipts.json":jbytes({"receipts":receipts})}
        if fresh_capture is not None: senior_files["fresh-current-state-capture.json"]=jbytes(fresh_capture)
        senior=dx_pack(senior_files,True)
    outdir=root/'.dx/collab'; outdir.mkdir(parents=True,exist_ok=True)
    accepted=outdir/'accepted-selection.dx.txt'; atomic_write(accepted,path.read_bytes())
    record_artifact(root,'chat-accept',accepted,'selection',{'decision':decision,'artifact':str(accepted.relative_to(root)),'evidenceHead':head,'acceptedAt':dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z')})
    if decision=='START_EXISTING_ISSUE':
        if legacy_semantic_package:
            state,ghdata,tracked,fresh_state=collect_git(root,repo,False,20,20)
            manifest={"schemaVersion":"1.0","packageType":"SENIOR_CHAT_START","repository":repo,"evidenceHead":head,"decision":decision}
            senior=dx_pack({"manifest.json":jbytes(manifest),"kickstart.md":files['senior-kickstart.md'],"senior-developer.md":LEGACY_SENIOR.encode(),"delivery-brief.md":files['delivery-brief.md'],"selection.json":files['selection.json'],"repository-state.json":jbytes(state),"repository-evidence.dx.txt":repo_evidence(root,tracked,262144,[]),"collaboration-contract.dx.txt":normalize_text_file(root/'.dx/collab.dx.txt') if (root/'.dx/collab.dx.txt').is_file() else dx_pack({"workflow.md":WORKFLOW.encode()},True)},True)
        if senior is None: raise Error('validated senior handoff was not materialized')
        out=outdir/'senior-chat-start.dx.txt'; atomic_write(out,senior)
        print('=== SENIOR CHAT READY ==='); print(f'Upload: {out}'); print('Send exactly: Start.')
    elif decision in {'REFINE_EXISTING_ISSUE','CREATE_WORK_ITEM','REPAIR_PLANNING_STRUCTURE'}:
        out=outdir/'planning-change.md'; atomic_write(out,files['planning-change.md'])
        d=selection['details']; body=outdir/'proposed-issue-body.md'
        if decision in {'REFINE_EXISTING_ISSUE','CREATE_WORK_ITEM'}:
            atomic_write(body,(d['body'].rstrip()+'\n').encode())
            if decision=='REFINE_EXISTING_ISSUE':
                cmd=f"gh issue edit {d['issue']['number']} --repo {repo} --title {json.dumps(d['title'])} --body-file {body.relative_to(root)}"
            else:
                cmd=f"gh issue create --repo {repo} --title {json.dumps(d['title'])} --body-file {body.relative_to(root)}"
            if d['milestone']: cmd+=f" --milestone {json.dumps(d['milestone'])}"
            for label in d['labels']: cmd+=f" --label {json.dumps(label)}"
        else:
            cmd=f"Review and apply the complete planning repair in {out.relative_to(root)} using the applicable gh issue or gh api command."
        print('=== PLANNING CHANGE READY ==='); print(f'Review: {out}'); print('Run:'); print(cmd); print('After the GitHub planning change, run: collab-chat-start.sh')
    else:
        print('=== USER DECISION REQUIRED ==='); print(selection['details']['question']); print('Recommendation: '+selection['details']['recommendation'])

# Issue 10 compatibility adapters: all production collection belongs to collab-evidence.py.
def _evidence_module():
    import importlib.util
    path=Path(__file__).with_name('collab-evidence.py')
    spec=importlib.util.spec_from_file_location('collab_evidence',path); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module

def collect_git(
    root,
    repo,
    github,
    recent_closed,
    recent_commits=20,
    relationships=None,
):
    evidence = _evidence_module()
    model = evidence.collect(
        root=root,
        repo=repo,
        includes=[],
        excludes=[],
        max_bytes=262144,
        recent=recent_commits,
        github=github,
        relationships=relationships,
        recent_closed=recent_closed,
    )
    current_state = evidence.current_state_record(model)
    return (
        evidence.repository_state(current_state),
        model["github"],
        model["git"]["trackedTree"],
        current_state,
    )

def repo_evidence(root,tracked,max_bytes,excludes,includes=None):
    e=_evidence_module(); return e.dx_files(e.selected(Path(root),tracked,includes or [],excludes,max_bytes))

def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('start'); s.add_argument('--repo'); s.add_argument('--out',default='.dx/collab/lead-chat-start.dx.txt'); s.add_argument('--max-file-bytes',type=int,default=262144); s.add_argument('--recent-closed',type=int,default=20); s.add_argument('--recent-commits',type=int,default=20); s.add_argument('--consumer-root'); s.add_argument('--include',action='append',default=[]); s.add_argument('--exclude',action='append',default=['.dx']); s.add_argument('--no-github',action='store_true'); s.add_argument('--dry-run',action='store_true')
    a=sub.add_parser('accept'); a.add_argument('package'); a.add_argument('--dry-run',action='store_true')
    args=p.parse_args()
    try:
        if args.cmd=='start': start(args)
        else: accept(args)
    except Error as e: print(f'ERROR: {e}',file=sys.stderr); return 1
    return 0

if __name__=='__main__': raise SystemExit(main())