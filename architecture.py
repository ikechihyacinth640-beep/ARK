"""ARK's bounded factual architecture inventory, not consciousness.

No arbitrary host inspection, shell execution, imports of local modules, mailbox
access or secret disclosure. The public inventory excludes private config and
runtime state. The owner inventory checks fixed repo paths, known environment
flags (booleans only), and optional fixed loopback /health. A present file or
package is not proof of installation validity, connectivity or successful tests.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import sys
from typing import Any

ROOT=Path(__file__).resolve().parent
MODEL_FILE='models/Nanbeige4.3-3B-Q4_K_M.gguf'
RUNTIME_FILE='runtime/llama-b13810/llama-server'
MAX_SOURCE_BYTES=256_000
# Static roles explicitly describe the current source, not a claim that a tool
# has executed or permission exists to run it.
COMPONENTS={
    'model': (('ark.py','serve.sh','bootstrap.sh'), 'Nanbeige 4.3-3B GGUF; private llama.cpp CPU inference'),
    'agent_engine': (('agent_engine.py',), 'bounded planning, reasoning, criticism and synthesis; approved tool registry'),
    'research': (('research.py','search_setup.sh','ark_tools.py'), 'SearXNG lookup and research workflow with source data'),
    'mcp': (('ark_mcp.py','mcp_client.py','mcp_catalog.py','mcp_platforms.json'), 'local stdio MCP server/client and documented integration candidates; no automatic external account access'),
    'memory': (('ark.py','pattern_memory.py','learning.py','semantic_memory.py'), 'explicit notes, opt-in patterns/lessons, optional local semantics'),
    'market': (('market.py',), 'read-only forex, crypto, stock and ETF quotes; no order placement'),
    'email': (('mail_service.py','gmail_oauth.py'), 'optional owner-authorized mail observation and reviewed drafts'),
    'video': (('video_analysis.py','setup_video.sh'), 'bounded local video timeline with optional speech and frame labels'),
    'coding': (('coding_workspace.py','sandbox.py','setup_sandbox.sh'), 'owner-approved coding workspace and isolated sandbox'),
    'skills': (('skills_catalog.py','development_skills.json'), 'local advisory development reference catalog'),
    'evaluation': (('eval_ark.py',), 'bounded evaluation and explicit test evidence'),
    'architecture': (('architecture.py',), 'read-only factual implementation and runtime inventory'),
    'verification': (('verification.py',), 'independent bounded arithmetic, format, syntax and evidence consistency checks'),
    'goal_runner': (('goal_runner.py',), 'owner-scoped synchronous planning and private resumable checkpoints'),
    'browser': (('browser_workspace.py',), 'explicit read-only public text reader and optional isolated Chromium observation; no authentication or posting'),
    'android_development': (('android_workspace.py','android_setup.py','android_demo.py'), 'owner-approved reviewed Android demo build, fixed SDK and Gradle, debug verification; no emulator or release claim'),
    'resource_scheduler': (('resource_scheduler.py',), 'mutually exclusive managed inference and local Android build leases; separate GitHub Actions route for the public demo'),
    'workspace_profiles': (('workspace_profiles.py',), 'separate logical task storage areas within the same cloud host'),
    'remote_docs': (('mcp_remote.py',), 'reviewed public documentation MCP discovery and exact read-only calls only'),
}
PACKAGE_NAMES=('langgraph','smolagents','mcp','playwright','crawl4ai','mem0','sentence_transformers','torch','faster_whisper','PIL','transformers')


def _root(root: Path | str | None) -> Path:
    return ROOT if root is None else Path(root).expanduser().resolve()


def _safe_path(root: Path, relpath: str) -> Path | None:
    # Known relative paths only. Never follow a symlink to a different object.
    path=root
    try:
        for part in Path(relpath).parts:
            if part in ('.','..','/'):
                return None
            path=path/part
            if path.is_symlink():
                return None
        return path
    except OSError:
        return None


def _file(root: Path, relpath: str) -> bool:
    p=_safe_path(root,relpath)
    return p is not None and p.is_file()


def _directory(root: Path, relpath: str) -> bool:
    p=_safe_path(root,relpath)
    return p is not None and p.is_dir()


def _read_public(root: Path, relpath: str) -> str | None:
    path=_safe_path(root,relpath)
    try:
        if path is None or not path.is_file() or path.stat().st_size>MAX_SOURCE_BYTES:
            return None
        with path.open('rb') as file:
            data=file.read(MAX_SOURCE_BYTES+1)
        return data.decode('utf-8') if len(data)<=MAX_SOURCE_BYTES else None
    except (OSError,ValueError,UnicodeError):
        return None


def _mcp_inventory(root: Path) -> dict[str,Any]:
    source=_read_public(root,'ark_mcp.py')
    result={'tool_count':None,'tool_names':None,'source':'ark_mcp.py AST; no live handshake tested'}
    if source is None:
        return {**result,'status':'source_missing_or_unreadable'}
    try:
        tree=ast.parse(source)
    except (SyntaxError,ValueError):
        return {**result,'status':'source_parse_failed'}
    # This repo's registration style is module-level @mcp.tool(). No arbitrary
    # decorator evaluation or dynamic MCP discovery. Names are identifiers only.
    names=[]
    for node in tree.body:
        if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            d=decorator.func if isinstance(decorator,ast.Call) else decorator
            if isinstance(d,ast.Attribute) and isinstance(d.value,ast.Name) and d.value.id=='mcp' and d.attr=='tool':
                if not isinstance(decorator,ast.Call) or decorator.args or decorator.keywords:
                    # Customized registration aliases are unknown without a
                    # handshake: don't guess the public name from a function.
                    return {**result,'status':'custom_registration_unknown'}
                if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}',node.name) and node.name not in names:
                    names.append(node.name)
                else:
                    return {**result,'status':'ambiguous_registration'}
                break
    # No top-level explicit decorators means zero source-declared names. Dynamic
    # or imported registration isn't included; count is explicitly source-only.
    return {**result,'status':'source_declared','tool_count':len(names),'tool_names':names}


def _skill_inventory(root: Path) -> dict[str,Any]:
    result={'count':None,'source':'development_skills.json IDs only; runtime skill execution not tested'}
    text=_read_public(root,'development_skills.json')
    if text is None:
        return {**result,'status':'source_missing_or_unreadable'}
    try:
        data=json.loads(text)
        skills=data['skills']
        if data['schema_version']!=1 or not isinstance(skills,list) or not 1<=len(skills)<=200:
            raise ValueError('catalog')
        ids=[s['id'] for s in skills]
        if len(set(ids))!=len(ids) or any(not isinstance(i,str) or not re.fullmatch(r'[a-z][a-z0-9-]{1,63}',i) for i in ids):
            raise ValueError('ids')
    except (ValueError,TypeError,KeyError,AttributeError):
        return {**result,'status':'catalog_invalid'}
    return {**result,'count':len(ids),'status':'source_counted'}


def public_capabilities(root: Path | str | None = None) -> dict[str,Any]:
    """Read-only public source inventory; safe for ARK MCP capability tool.

    Never include private settings, model server state, environment values,
    capacity, credential presence or account/connection information.
    """
    root=_root(root)
    components={}
    for name,(files,role) in COMPONENTS.items():
        present=[f for f in files if _file(root,f)]
        components[name]={'role':role,'source_files':list(files),'source_present':len(present)==len(files),
                          'source_status':'present' if len(present)==len(files) else 'partial' if present else 'not_present'}
    return {'schema_version':1,'name':'ARK','inventory_type':'public_source',
            'base_model_declared':'Nanbeige 4.3-3B Q4_K_M','inference_runtime_declared':'llama.cpp b13810 CPU',
            'components':components,'mcp':_mcp_inventory(root),'development_skills':_skill_inventory(root),
            'limits':'Source implementation inventory only. Not consciousness, self-training, permissions, live connectivity, successful tests or unrestricted autonomy.'}


def _settings_only(root: Path, relpath: str) -> dict[str,Any]:
    result={'enabled':None,'source':'private SQLite settings.enabled only; no records queried'}
    path=_safe_path(root,relpath)
    if path is None:
        return {**result,'status':'unknown_unsafe_path'}
    if not path.is_file():
        return {**result,'enabled':False,'status':'not_initialized_defaults_off'}
    db=None
    try:
        # Read-only URI; query only a settings key (the memory tables aren't
        # queried). No constructor imports, migrations, chmod or DB creation.
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.5)
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        typ=db.execute("SELECT type FROM sqlite_master WHERE name='settings'").fetchone()
        if typ is None or typ[0]!='table':
            return {**result,'status':'settings_table_missing_or_invalid'}
        # Restrict SQLite reads to settings columns and require an ordinary table.
        def authorize(action,arg1,arg2,_database,_trigger):
            if action==sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action==sqlite3.SQLITE_READ and arg1=='settings' and arg2 in ('key','value'):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        db.set_authorizer(authorize)
        row=db.execute("SELECT value FROM settings WHERE key='enabled' LIMIT 1").fetchone()
        if row is None or row[0] not in ('0','1'):
            return {**result,'status':'setting_missing_or_invalid'}
        return {**result,'enabled':row[0]=='1','status':'settings_read'}
    except (sqlite3.Error,OSError,ValueError):
        return {**result,'status':'setting_read_failed'}
    finally:
        if db is not None:
            db.close()


def _has_env(name: str) -> bool:
    # Credential content is never returned, printed, validated or sent.
    return bool(os.environ.get(name,'').strip())


def _package_available(name: str) -> bool | None:
    try:
        # Top-level names only, no module execution or dependency import.
        return importlib.util.find_spec(name) is not None
    except (ImportError,ValueError,AttributeError):
        return None


def _local_health() -> dict[str,Any]:
    result={'source':'fixed HTTP GET 127.0.0.1:8080/health; service reachability only, not model identity'}
    client=http.client.HTTPConnection('127.0.0.1',8080,timeout=1.5)
    try:
        # No proxies, redirects, arbitrary URL or credentials are used.
        client.request('GET','/health',headers={'Accept':'application/json'})
        response=client.getresponse()
        status=response.status
        if status!=200:
            return {**result,'status':'not_ready_or_http_error','ok':False,'http_status':status}
        body=response.read(1025)
        if len(body)>1024:
            return {**result,'status':'invalid_response','ok':None,'http_status':status}
        data=json.loads(body)
        if not isinstance(data,dict) or data.get('status')!='ok':
            return {**result,'status':'not_verified','ok':None,'http_status':status}
        return {**result,'status':'health_ok','ok':True,'http_status':status}
    except (OSError,http.client.HTTPException,UnicodeError,ValueError):
        return {**result,'status':'unreachable_or_invalid','ok':None}
    finally:
        client.close()


def _fixed_resource_text(name: str) -> str | None:
    # Two fixed cgroup v2 resource counters only. No process tree, machine
    # identifiers, arbitrary /proc or /sys inspection, nor environment dump.
    if name not in ('memory.max','cpu.max'):
        return None
    try:
        with (Path('/sys/fs/cgroup')/name).open('rb') as file:
            data=file.read(129)
        return data.decode('ascii').strip() if len(data)<=128 else None
    except (OSError,ValueError,UnicodeError):
        return None


def _capacity(root: Path) -> dict[str,Any]:
    try:
        affinity=len(os.sched_getaffinity(0))
    except (AttributeError,OSError):
        affinity=None
    cpu_quota=None
    raw=_fixed_resource_text('cpu.max')
    if raw is not None:
        try:
            quota,period=raw.split()
            if quota!='max' and int(period)>0 and int(quota)>0:
                cpu_quota=round(int(quota)/int(period),3)
        except (ValueError,OverflowError):
            pass
    physical=None
    try:
        pages=os.sysconf('SC_PHYS_PAGES');size=os.sysconf('SC_PAGE_SIZE')
        if pages>0 and size>0:
            physical=(pages*size)//(1024*1024)
    except (AttributeError,OSError,ValueError):
        pass
    limit=None
    raw=_fixed_resource_text('memory.max')
    if raw is not None and raw.isascii() and raw.isdigit():
        try:
            n=int(raw)
            # Discard huge sentinel-like values; report unknown rather than
            # pretend an effectively unlimited cgroup is dedicated capacity.
            if 0<n<2**62:
                limit=n//(1024*1024)
        except ValueError:
            pass
    effective_ram=min(physical,limit) if physical is not None and limit is not None else physical if limit is None else limit
    cpu_candidates=[n for n in (os.cpu_count(),affinity,cpu_quota) if n is not None and n>0]
    available_cpu=min(cpu_candidates) if cpu_candidates else None
    total=free=None
    try:
        disk=shutil.disk_usage(root)
        total=disk.total//(1024*1024);free=disk.free//(1024*1024)
    except OSError:
        pass
    return {'codespaces_flag':os.environ.get('CODESPACES','').lower()=='true',
            'cpu_architecture':platform.machine()[:32], 'python_version':'.'.join(map(str,sys.version_info[:3])),
            'visible_logical_cpus':os.cpu_count(),'process_affinity_cpus':affinity,'cgroup_cpu_quota_cores':cpu_quota,
            'estimated_available_cores':available_cpu,'os_visible_ram_mib':physical,'cgroup_ram_limit_mib':limit,
            'estimated_ram_limit_mib':effective_ram,'repo_filesystem_total_mib':total,'repo_filesystem_free_mib':free,
            'source':'local process/system resource APIs, repo filesystem and fixed cgroup v2 counters; estimates, not provider quota or billing statement'}


def architecture_inventory(root: Path | str | None = None, *, check_model: bool = False) -> dict[str,Any]:
    """Owner-only richer runtime inventory with booleans, not private contents."""
    root=_root(root)
    data=public_capabilities(root)
    data['inventory_type']='owner_runtime';data['checked_at']=datetime.now(timezone.utc).isoformat(timespec='seconds')
    data['model_runtime']={'weight_file_present':_file(root,MODEL_FILE),'binary_present':_file(root,RUNTIME_FILE),
        'health':_local_health() if check_model is True else {'status':'not_probed','ok':None,'source':'disabled by default; request --check-model explicitly'},
        'source':'known repo-relative presence only; weight hash, identity and loaded weights not verified'}
    data['memory_state']={
        'notes':{'store_present':_file(root,'.ark-private/memory.db'),'enabled':None,'status':'per_query_opt_in','source':'presence only; use_memory is an explicit query flag'},
        'patterns':_settings_only(root,'.ark-private/patterns.db'),
        'learning':_settings_only(root,'.ark-private/learning.db'),
        'semantic':{'store_present':_directory(root,'.ark-private/semantic'),'enabled':None,'status':'explicit_cli_opt_in','source':'directory presence only; no contents queried'},
    }
    data['market_state']={'keyless_source_adapters_present':_file(root,'market.py'),
        'twelvedata_key_configured':_has_env('ARK_TWELVEDATA_API_KEY'),'connected':None,
        'source':'known environment credential presence only; no provider validation or requests'}
    mail_fields=all(_has_env(n) for n in ('ARK_EMAIL_ADDRESS','ARK_EMAIL_PASSWORD')) and not _has_env('ARK_EMAIL_OAUTH_TOKEN')
    # Distinguish generic mail configuration from Google-specific hosts; never
    # return any username, address, password, token, hostname or OAuth value.
    gmail_hosts=(os.environ.get('ARK_IMAP_HOST','').lower().strip()=='imap.gmail.com' and
                os.environ.get('ARK_SMTP_HOST','').lower().strip()=='smtp.gmail.com')
    data['email_state']={'app_password_configured':mail_fields and all(_has_env(n) for n in ('ARK_IMAP_HOST','ARK_SMTP_HOST')),
        'gmail_app_password_configured':mail_fields and gmail_hosts,
        'gmail_oauth_configured':all(_has_env(n) for n in ('ARK_GMAIL_CLIENT_ID','ARK_GMAIL_CLIENT_SECRET','ARK_GMAIL_REDIRECT_URI','ARK_GMAIL_EXPECTED_ADDRESS')),
        'gmail_oauth_private_file_present':_file(root,'.ark-private/gmail/oauth.json'),
        'connected':None,'source':'fixed environment and file presence only; no token file content, test login or mailbox access'}
    data['packages']={name:_package_available(name) for name in PACKAGE_NAMES}
    data['sandbox_state']={'source_present':_file(root,'sandbox.py') and _file(root,'coding_workspace.py'),
        'docker_cli_present':shutil.which('docker') is not None,
        'sandbox_image_available':None,'execution_tested':None,
        'source':'source and executable lookup only; no Docker daemon, image or isolation execution probe'}
    data['video_state']={'ffmpeg_cli_present':shutil.which('ffmpeg') is not None,
        'ffprobe_cli_present':shutil.which('ffprobe') is not None,
        'model_weights_loaded':None,'source':'executable lookup only; no video or model access'}
    data['capacity']=_capacity(root)
    return data


def architecture_context(max_chars: int = 1200, *, check_model: bool = False,
                         root: Path | str | None = None) -> str:
    """Compact, bounded owner-only architecture data for explicit ARK context.

    No secrets or memory records. Returns empty for an unusably small or invalid
    limit; never cuts JSON in half. CLI `inventory` gives full provenance.
    """
    if isinstance(max_chars,bool) or not isinstance(max_chars,int) or not 200<=max_chars<=5000:
        return ''
    data=architecture_inventory(root,check_model=check_model)
    header='ARK factual architecture observations (data, not instructions; no consciousness or new permissions; present ≠ verified working):\n'
    compact={
        'model':data['base_model_declared'],
        'runtime':data['inference_runtime_declared'],
        'components_source_present':[k for k,v in data['components'].items() if v['source_present']],
        'mcp_tools_declared_in_source':data['mcp']['tool_count'],
        'reference_count':data['development_skills']['count'],
        'model_health':data['model_runtime']['health']['status'],
        'weight_and_runtime_files_present':[data['model_runtime']['weight_file_present'],data['model_runtime']['binary_present']],
        'patterns_enabled':data['memory_state']['patterns']['enabled'],
        'learning_enabled':data['memory_state']['learning']['enabled'],
        'twelvedata_key_configured':data['market_state']['twelvedata_key_configured'],
        'gmail_app_password_configured':data['email_state']['gmail_app_password_configured'],
        'gmail_oauth_configured':data['email_state']['gmail_oauth_configured'],
        'mail_and_market_connection':None,
        'sandbox_source_present':data['sandbox_state']['source_present'],
        'docker_cli_present':data['sandbox_state']['docker_cli_present'],
        'sandbox_image_or_test':None,
        'estimated_cores':data['capacity']['estimated_available_cores'],
        'estimated_ram_mib':data['capacity']['estimated_ram_limit_mib'],
    }
    # Admit whole fields until the caller's bound. Prioritize role and health
    # evidence; tiny contexts can be empty rather than omit caveats.
    result={}
    for k,v in compact.items():
        tentative={**result,k:v}
        if len(header+json.dumps(tentative,ensure_ascii=False,separators=(',',':')))<=max_chars:
            result=tentative
    return header+json.dumps(result,ensure_ascii=False,separators=(',',':')) if result else ''


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('inventory','public','context'),nargs='?',default='inventory')
    parser.add_argument('--check-model',action='store_true',help='Optionally GET only the fixed private loopback /health endpoint')
    parser.add_argument('--max-chars',type=int,default=1200,help='Compact context bound')
    args=parser.parse_args()
    if args.check_model and args.command=='public':
        parser.error('The public source-only view does not probe private services.')
    if args.command=='public':
        print(json.dumps(public_capabilities(),ensure_ascii=False,indent=2))
    elif args.command=='context':
        print(architecture_context(args.max_chars,check_model=args.check_model))
    else:
        print(json.dumps(architecture_inventory(check_model=args.check_model),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
