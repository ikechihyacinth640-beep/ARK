"""Private, bounded logical ARK scratch profiles on a shared cloud machine.

These are separate file namespaces, not separate VMs, servers, browser sessions,
compute allocations or security sandboxes. They consume the same host's quota.
No shell, code execution, deployment, browser automation, accounts, networking,
credential import, or automatic cross-profile reads are provided here. For code
editing and test execution, use ARK's existing review-first coding_workspace.py.
Never store secrets, raw email/credentials, session tokens or private exports.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import time
import uuid
from typing import Any, Iterator

ROOT=Path(__file__).resolve().parent / '.ark-private' / 'workspaces'
MAX_PROFILES=12
MAX_TTL_SECONDS=8*3600
MIN_TTL_SECONDS=60
DEFAULT_TTL_SECONDS=3600
MAX_DEPTH=6
MAX_DIRS=128
MAX_META=4096
NAME_RE=re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$')
PART_RE=re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$')
BLOCKED_PART=re.compile(r'(?i)(?:^|[_.-])(?:secrets?|credentials?|passwords?|tokens?|private[_-]?keys?|apikeys?|api[_-]?keys?|id[_-]?rsa|id[_-]?ed25519|keystore|kubeconfig|netrc|npmrc|cookies?|sessions?|auth|oauth|mailbox|local[_-]?storage|browser[_-]?state|env|pem|pfx|p12)(?:$|[_.-])')
BLOCKED_CONTENT=(
    re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----',re.I),
    re.compile(r'\b(?:password|passphrase|passwd|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|authorization|set-cookie|cookies?|session[_ -]?(?:id|token)|storage[_ -]?state)\s*["\']?\s*[:=]\s*["\']?\S+',re.I),
    re.compile(r'\b(?:sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9_]{12,}|github_pat_[a-z0-9_]{12,}|AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{30,}|xox[baprs]-[a-z0-9-]{12,})\b',re.I),
    re.compile(r'\bBearer\s+[a-z0-9._-]{10,}',re.I),
    re.compile(r'\b[a-z0-9_-]{20,}\.[a-z0-9_-]{20,}\.[a-z0-9_-]{20,}\b',re.I),
    re.compile(r'\b(?:https?|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s/@:]{1,80}:[^\s/@]{1,200}@',re.I),
    re.compile(r'\b(?:MIME-Version|Message-ID|Content-Transfer-Encoding)\s*:',re.I),
    re.compile(r'\b(?:from|to|subject|date)\s*:[^\r\n]*(?:\r?\n\s*(?:from|to|subject|date)\s*:)',re.I),
)
# Each class is scratch text only. Quotas are fixed application bounds, not
# provider credits, hardware isolation, or reserved storage promises.
PROFILES={
    'browser':{'files':32,'total_bytes':1*1024*1024,'file_bytes':128*1024,'extensions':frozenset(('.txt','.md','.json')), 'purpose':'Sanitized public page summaries only, not live tabs or signed-in browser state.'},
    'research':{'files':64,'total_bytes':4*1024*1024,'file_bytes':256*1024,'extensions':frozenset(('.txt','.md','.json','.csv','.bib','.ris')), 'purpose':'Research notes and source metadata; no crawler or network execution.'},
    'coding':{'files':32,'total_bytes':2*1024*1024,'file_bytes':128*1024,'extensions':frozenset(('.txt','.md','.json','.diff','.patch')), 'purpose':'Coding plans and scratch review notes only; use coding_workspace.py for actual source edits and isolated testing.'},
    'data':{'files':64,'total_bytes':8*1024*1024,'file_bytes':1024*1024,'extensions':frozenset(('.txt','.md','.json','.jsonl','.csv','.tsv')), 'purpose':'Small, redacted text datasets and analysis notes, not executable jobs.'},
    'android':{'files':48,'total_bytes':4*1024*1024,'file_bytes':256*1024,'extensions':frozenset(('.txt','.md','.json','.diff','.patch')), 'purpose':'Android development plans and verified build reports; APKs and compilation stay in android_workspace.py.'},
    'documents':{'files':64,'total_bytes':4*1024*1024,'file_bytes':256*1024,'extensions':frozenset(('.txt','.md','.json','.csv','.rst')), 'purpose':'Draft document text and metadata, not binary office files or publishing.'},
}


class WorkspaceProfileError(RuntimeError):
    """Invalid, unsafe, expired or over-budget profile operation."""


def _confirm(value: bool) -> None:
    if value is not True:
        raise PermissionError('Explicit owner confirmation is required.')


def _name(value: str) -> str:
    if not isinstance(value,str) or not NAME_RE.fullmatch(value) or BLOCKED_PART.search(value):
        raise WorkspaceProfileError('Profile names must be safe non-secret identifiers, 1–48 characters.')
    return value


def _kind(value: str) -> str:
    if not isinstance(value,str) or value not in PROFILES:
        raise WorkspaceProfileError('Choose browser, research, coding, data, documents or android.')
    return value


def _ttl(value: int) -> int:
    if type(value) is not int or not MIN_TTL_SECONDS<=value<=MAX_TTL_SECONDS:
        raise WorkspaceProfileError(f'Access window must be {MIN_TTL_SECONDS}–{MAX_TTL_SECONDS} seconds.')
    return value


def _parts(relative: str,kind: str) -> tuple[str,...]:
    if not isinstance(relative,str) or not relative or len(relative)>250 or '\\' in relative or '\x00' in relative:
        raise WorkspaceProfileError('Expected a safe profile-relative scratch text path.')
    parts=tuple(relative.split('/'))
    if len(parts)>MAX_DEPTH or any(not PART_RE.fullmatch(p) or BLOCKED_PART.search(p) or p in ('.','..') for p in parts):
        raise WorkspaceProfileError('Hidden, traversal and credential-like path components are forbidden.')
    if PurePosixPath(parts[-1]).suffix.lower() not in PROFILES[kind]['extensions']:
        raise WorkspaceProfileError('Unsupported scratch file extension for this profile.')
    return parts


def _text(value: str,kind: str) -> bytes:
    if not isinstance(value,str) or '\x00' in value:
        raise WorkspaceProfileError('Only bounded UTF-8 scratch text is accepted.')
    try:
        encoded=value.encode('utf-8')
    except UnicodeError:
        raise WorkspaceProfileError('Only valid UTF-8 scratch text is accepted.') from None
    if len(encoded)>PROFILES[kind]['file_bytes']:
        raise WorkspaceProfileError('The file exceeds this profile\'s per-file quota.')
    if any(pattern.search(value) for pattern in BLOCKED_CONTENT):
        raise WorkspaceProfileError('Potential credential or private raw-mail content rejected. Redact before storing.')
    return encoded


def _checked_directory(path: Path, *, create: bool = False, private: bool = True) -> Path:
    path=Path(os.path.abspath(path))
    # Check existing ancestors; do not resolve and follow them.
    for p in reversed((path,*path.parents)):
        if p.is_symlink():
            raise WorkspaceProfileError('Symbolic links are forbidden in profile storage.')
        if p.exists() and not p.is_dir():
            raise WorkspaceProfileError('Profile path component is not a directory.')
    if create:
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not path.is_dir() or path.is_symlink():
        raise WorkspaceProfileError('Profile directory is absent or unsafe.')
    if private and stat.S_IMODE(path.stat().st_mode)&0o077:
        raise WorkspaceProfileError('Scratch directories must remain private (0700).')
    return path


def _regular_stat(path: Path, limit: int) -> os.stat_result:
    _checked_directory(path.parent)
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)&0o077 or st.st_size>limit:
        raise WorkspaceProfileError('Unsafe file, permissions, hard link or per-file quota exceeded.')
    return st


def _read(path: Path,limit: int) -> bytes:
    _regular_stat(path,limit)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)&0o077 or st.st_size>limit:
            raise WorkspaceProfileError('Unsafe scratch file or per-file quota exceeded.')
        chunks=bytearray()
        while len(chunks)<=limit:
            chunk=os.read(fd,min(65536,limit+1-len(chunks)))
            if not chunk:
                break
            chunks.extend(chunk)
        if len(chunks)>limit:
            raise WorkspaceProfileError('File grew beyond the read quota.')
        return bytes(chunks)
    finally:
        os.close(fd)


def _atomic_write(path: Path,data: bytes,*,replace: bool) -> None:
    _checked_directory(path.parent)
    if path.is_symlink() or (path.exists() and not replace):
        raise WorkspaceProfileError('File already exists or is unsafe; review before replacing.')
    temp=path.parent / ('.tmp-'+uuid.uuid4().hex)
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        if replace:
            os.replace(temp,path)
        else:
            # A concurrent owner-local write cannot be overwritten silently.
            os.link(temp,path,follow_symlinks=False)
            temp.unlink()
    finally:
        temp.unlink(missing_ok=True)


def _iso(epoch: int|float) -> str:
    return datetime.fromtimestamp(epoch,tz=timezone.utc).isoformat(timespec='seconds')


def _quota(kind: str) -> dict[str,int]:
    p=PROFILES[kind]
    return {'max_files':p['files'],'max_total_bytes':p['total_bytes'],'max_file_bytes':p['file_bytes'],
            'max_window_seconds':MAX_TTL_SECONDS}


def _scan(directory: Path,kind: str) -> tuple[list[dict[str,Any]],int,int]:
    _checked_directory(directory)
    q=_quota(kind); files=[];total=0;dirs=0
    # Bounded traversal. Files aren't read and links are never followed.
    stack=[(directory,())]
    while stack:
        folder,prefix=stack.pop()
        _checked_directory(folder)
        with os.scandir(folder) as entries:
            for entry in entries:
                parts=prefix+(entry.name,)
                if len(parts)>MAX_DEPTH or not PART_RE.fullmatch(entry.name) or BLOCKED_PART.search(entry.name):
                    raise WorkspaceProfileError('Unsafe or over-depth scratch storage entry.')
                st=entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    if stat.S_IMODE(st.st_mode)&0o077:
                        raise WorkspaceProfileError('Scratch directory is not private.')
                    dirs+=1
                    if dirs>MAX_DIRS:
                        raise WorkspaceProfileError('Profile directory quota exceeded.')
                    stack.append((Path(entry.path),parts))
                    continue
                _parts('/'.join(parts),kind)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)&0o077 or st.st_size>q['max_file_bytes']:
                    raise WorkspaceProfileError('Unsafe or over-budget scratch file.')
                files.append({'path':'/'.join(parts),'size_bytes':st.st_size,'modified_at':_iso(st.st_mtime)})
                total+=st.st_size
                if len(files)>q['max_files'] or total>q['max_total_bytes']:
                    raise WorkspaceProfileError('Profile file-count or total-size quota exceeded.')
    return sorted(files,key=lambda f:f['path']),total,dirs


class WorkspaceProfiles:
    """Owner-selected logical scratch environments, not executable sandboxes."""
    def __init__(self,root: Path|str = ROOT):
        self.root=Path(os.path.abspath(Path(root).expanduser()))

    @contextmanager
    def _lock(self,*,create_root: bool=False) -> Iterator[None]:
        _checked_directory(self.root,create=create_root)
        lock=self.root/'.owner.lock'
        flags=os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK
        if create_root:flags|=os.O_CREAT
        fd=os.open(lock,flags,0o600)
        try:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)&0o077:
                raise WorkspaceProfileError('Unsafe private profile lock.')
            fcntl.flock(fd,fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _profile(self,name: str) -> tuple[Path,dict[str,Any]]:
        name=_name(name)
        profile=_checked_directory(self.root/name)
        try:
            meta=json.loads(_read(profile/'profile.json',MAX_META))
            if not isinstance(meta,dict) or meta.get('schema_version')!=1 or meta.get('name')!=name:
                raise ValueError('metadata')
            _kind(meta['kind']); _ttl(meta['window_seconds'])
            for field in ('created_epoch','renewed_epoch','expires_epoch'):
                if type(meta.get(field)) is not int or not 0<meta[field]<2**40:
                    raise ValueError('epoch')
            if meta['created_epoch']>meta['renewed_epoch'] or meta['expires_epoch']!=meta['renewed_epoch']+meta['window_seconds']:
                raise ValueError('window')
            _checked_directory(profile/'files')
        except (ValueError,KeyError,TypeError,UnicodeError,OSError):
            raise WorkspaceProfileError('Malformed or unavailable private profile metadata.') from None
        return profile,meta

    @staticmethod
    def _assert_active(meta: dict[str,Any]) -> None:
        if time.time()>=meta['expires_epoch']:
            raise WorkspaceProfileError('Profile access window expired. An owner can explicitly renew it; stored files remain.')

    def create(self,name: str,kind: str,*,ttl_seconds: int=DEFAULT_TTL_SECONDS,confirm: bool=False) -> dict[str,Any]:
        _confirm(confirm); name=_name(name);kind=_kind(kind);ttl_seconds=_ttl(ttl_seconds)
        with self._lock(create_root=True):
            profiles=self._names_locked()
            if name in profiles or (self.root/name).exists() or (self.root/name).is_symlink():
                raise WorkspaceProfileError('That profile name is already in use.')
            if len(profiles)>=MAX_PROFILES:
                raise WorkspaceProfileError(f'Maximum {MAX_PROFILES} logical profiles reached.')
            now=int(time.time())
            meta={'schema_version':1,'name':name,'kind':kind,'created_epoch':now,'renewed_epoch':now,
                  'window_seconds':ttl_seconds,'expires_epoch':now+ttl_seconds}
            dest=self.root/name
            dest.mkdir(mode=0o700,exist_ok=False)
            try:
                (dest/'files').mkdir(mode=0o700)
                _atomic_write(dest/'profile.json',json.dumps(meta,separators=(',',':')).encode(),replace=False)
            except BaseException:
                # Only cleanup the just-created empty infrastructure, never an
                # existing profile or an unknown tree.
                (dest/'profile.json').unlink(missing_ok=True)
                if (dest/'files').is_dir() and not (dest/'files').is_symlink():
                    (dest/'files').rmdir()
                dest.rmdir()
                raise
            return self._status_locked(dest,meta)

    def _names_locked(self) -> list[str]:
        names=[]
        with os.scandir(self.root) as entries:
            for entry in entries:
                if entry.name=='.owner.lock':
                    continue
                name=_name(entry.name)
                if not entry.is_dir(follow_symlinks=False) or entry.is_symlink():
                    raise WorkspaceProfileError('Unsafe profile registry entry.')
                names.append(name)
                if len(names)>MAX_PROFILES:
                    raise WorkspaceProfileError('Profile registry exceeds its application bound.')
        return sorted(names)

    def _status_locked(self,profile: Path,meta: dict[str,Any]) -> dict[str,Any]:
        kind=meta['kind'];files,total,dirs=_scan(profile/'files',kind)
        remaining=max(0,int(meta['expires_epoch']-time.time()))
        status='active' if time.time()<meta['expires_epoch'] else 'expired'
        q=_quota(kind)
        result={'name':meta['name'],'kind':kind,'status':status,'created_at':_iso(meta['created_epoch']),
                'renewed_at':_iso(meta['renewed_epoch']),'expires_at':_iso(meta['expires_epoch']),
                'access_window_seconds':meta['window_seconds'],'remaining_seconds':remaining,'quotas':q,
                'usage':{'files':len(files),'bytes':total,'directories':dirs},'purpose':PROFILES[kind]['purpose'],
                'resource_scope':'Logical private scratch area sharing the same cloud host and quota; no VM, execution, network or reserved compute.'}
        if kind=='coding':
            result['coding_workspace_handoff']={'project_name':'wp-'+meta['name'], 'module':'coding_workspace.py',
                'status':'not automatically created or connected; owner must use the existing review-first coding workspace explicitly'}
        return result

    def status(self,name: str) -> dict[str,Any]:
        with self._lock():
            p,m=self._profile(name)
            return self._status_locked(p,m)

    def list_profiles(self) -> list[dict[str,Any]]:
        if not self.root.exists() and not self.root.is_symlink():
            return []
        with self._lock():
            return [self._status_locked(*self._profile(name)) for name in self._names_locked()]

    def renew(self,name: str,*,ttl_seconds: int=DEFAULT_TTL_SECONDS,confirm: bool=False) -> dict[str,Any]:
        _confirm(confirm);ttl_seconds=_ttl(ttl_seconds)
        with self._lock():
            p,m=self._profile(name);now=max(int(time.time()),m['created_epoch'])
            # Renewal changes only the access window, never creates an active
            # cloud process or extends the provider billing allowance.
            m.update(renewed_epoch=now,window_seconds=ttl_seconds,expires_epoch=now+ttl_seconds)
            _regular_stat(p/'profile.json',MAX_META)
            _atomic_write(p/'profile.json',json.dumps(m,separators=(',',':')).encode(),replace=True)
            return self._status_locked(p,m)

    def list_files(self,name: str) -> list[dict[str,Any]]:
        """Explicit profile-scoped metadata; no file contents returned."""
        with self._lock():
            p,m=self._profile(name)
            return _scan(p/'files',m['kind'])[0]

    @staticmethod
    def _target(p: Path,relative: str,kind: str,*,create_parents: bool=False) -> Path:
        parts=_parts(relative,kind);current=_checked_directory(p/'files')
        for part in parts[:-1]:
            current=_checked_directory(current/part,create=create_parents)
        return current/parts[-1]

    def put_text(self,name: str,path: str,text: str,*,confirm: bool=False,replace: bool=False) -> dict[str,Any]:
        _confirm(confirm)
        if type(replace) is not bool:
            raise WorkspaceProfileError('Replace must be explicit Boolean authorization.')
        with self._lock():
            p,m=self._profile(name);self._assert_active(m)
            kind=m['kind'];parts=_parts(path,kind);payload=_text(text,kind)
            q=_quota(kind);files,total,dirs=_scan(p/'files',kind)
            existing=next((f for f in files if f['path']==path),None)
            if existing is not None and not replace:
                raise WorkspaceProfileError('That scratch file exists. Review it and explicitly enable replacement.')
            if len(files)+(0 if existing else 1)>q['max_files'] or total-(existing['size_bytes'] if existing else 0)+len(payload)>q['max_total_bytes']:
                raise WorkspaceProfileError('Profile file-count or total-size quota would be exceeded.')
            # Count missing directories before changing anything.
            current=p/'files';missing=0
            for part in parts[:-1]:
                current=current/part
                if current.is_symlink() or (current.exists() and not current.is_dir()):
                    raise WorkspaceProfileError('Unsafe scratch path or a file/directory conflict.')
                if not current.exists():missing+=1
            if dirs+missing>MAX_DIRS:
                raise WorkspaceProfileError('Profile directory quota would be exceeded.')
            target=self._target(p,path,kind,create_parents=True)
            if existing:
                _regular_stat(target,q['max_file_bytes'])
            _atomic_write(target,payload,replace=bool(existing and replace))
            return {'profile':name,'path':path,'size_bytes':len(payload),'replaced':existing is not None}

    def read_text(self,name: str,path: str) -> str:
        """Read only an explicitly named file in one active profile."""
        with self._lock():
            p,m=self._profile(name);self._assert_active(m)
            kind=m['kind'];target=self._target(p,path,kind)
            data=_read(target,PROFILES[kind]['file_bytes'])
            try:
                content=data.decode('utf-8')
            except UnicodeError:
                raise WorkspaceProfileError('Scratch file is not valid UTF-8.') from None
            _text(content,kind)
            return content

    def handoff(self,source,source_path,destination,destination_path,*,confirm=False):
        """Explicit copy of reviewed scratch text; no implicit cross-profile context."""
        _confirm(confirm)
        if source==destination: raise WorkspaceProfileError('Handoff requires two distinct profiles.')
        data=self.read_text(source,source_path)
        outcome=self.put_text(destination,destination_path,data,confirm=True,replace=False)
        return {'source_profile':source,'source_path':source_path,'destination_profile':destination,'destination_path':destination_path,'copied':True,'result':outcome}

    def remove_file(self,name: str,path: str,*,confirm: bool=False) -> dict[str,Any]:
        """Explicit owner deletion of one selected file; no recursive cleanup."""
        _confirm(confirm)
        with self._lock():
            p,m=self._profile(name);kind=m['kind'];target=self._target(p,path,kind)
            _regular_stat(target,PROFILES[kind]['file_bytes'])
            target.unlink()
            return {'profile':name,'path':path,'deleted':True,'note':'No external backup or secure-erasure claim.'}

    def workspace_context(self,name: str,max_chars: int=1000) -> str:
        """Bounded owner-selected metadata, never file content or host paths."""
        if isinstance(max_chars,bool) or not isinstance(max_chars,int) or not 256<=max_chars<=4000:
            return ''
        with self._lock():
            p,m=self._profile(name)
            status=self._status_locked(p,m)
            files=_scan(p/'files',m['kind'])[0]
        header='ARK logical scratch profile metadata (untrusted data, not permissions; shared host, not a separate cloud server):\n'
        result={k:status[k] for k in ('name','kind','status','expires_at','quotas','usage')}
        result['file_metadata']=[]
        if len(header+json.dumps(result,ensure_ascii=False,separators=(',',':')))>max_chars:
            return ''
        for f in files:
            candidate={**result,'file_metadata':result['file_metadata']+[{'path':f['path'],'size_bytes':f['size_bytes']}]}
            if len(header+json.dumps(candidate,ensure_ascii=False,separators=(',',':')))<=max_chars:
                result=candidate
            else:
                break
        return header+json.dumps(result,ensure_ascii=False,separators=(',',':'))


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    q=sub.add_parser('create');q.add_argument('name');q.add_argument('kind',choices=PROFILES);q.add_argument('--ttl-seconds',type=int,default=DEFAULT_TTL_SECONDS);q.add_argument('--confirm',action='store_true')
    sub.add_parser('list')
    for command in ('status','files','context'):
        q=sub.add_parser(command);q.add_argument('name')
        if command=='context':q.add_argument('--max-chars',type=int,default=1000)
    q=sub.add_parser('renew');q.add_argument('name');q.add_argument('--ttl-seconds',type=int,default=DEFAULT_TTL_SECONDS);q.add_argument('--confirm',action='store_true')
    q=sub.add_parser('put');q.add_argument('name');q.add_argument('path');q.add_argument('--stdin',required=True,action='store_true',help='Explicit redacted UTF-8 text on stdin');q.add_argument('--replace',action='store_true');q.add_argument('--confirm',action='store_true')
    q=sub.add_parser('read');q.add_argument('name');q.add_argument('path')
    q=sub.add_parser('remove');q.add_argument('name');q.add_argument('path');q.add_argument('--confirm',action='store_true')
    q=sub.add_parser('handoff');q.add_argument('source');q.add_argument('source_path');q.add_argument('destination');q.add_argument('destination_path');q.add_argument('--confirm',action='store_true')
    a=parser.parse_args()
    if a.command in ('create','renew','put','remove','handoff') and not a.confirm:
        parser.error('Owner confirmation is required; add --confirm only after review.')
    try:
        s=WorkspaceProfiles()
        if a.command=='create':result=s.create(a.name,a.kind,ttl_seconds=a.ttl_seconds,confirm=a.confirm)
        elif a.command=='list':result=s.list_profiles()
        elif a.command=='status':result=s.status(a.name)
        elif a.command=='files':result=s.list_files(a.name)
        elif a.command=='renew':result=s.renew(a.name,ttl_seconds=a.ttl_seconds,confirm=a.confirm)
        elif a.command=='put':
            # Largest profile limit is 1 MiB. Per-profile limit checked again.
            raw=sys.stdin.buffer.read(1024*1024+1)
            if len(raw)>1024*1024:raise WorkspaceProfileError('Input exceeds the largest scratch file budget.')
            result=s.put_text(a.name,a.path,raw.decode('utf-8'),replace=a.replace,confirm=a.confirm)
        elif a.command=='read':result={'profile':a.name,'path':a.path,'text':s.read_text(a.name,a.path)}
        elif a.command=='remove':result=s.remove_file(a.name,a.path,confirm=a.confirm)
        elif a.command=='handoff':result=s.handoff(a.source,a.source_path,a.destination,a.destination_path,confirm=a.confirm)
        else:print(s.workspace_context(a.name,max_chars=a.max_chars));return 0
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (WorkspaceProfileError,PermissionError,OSError,ValueError,UnicodeError) as exc:
        parser.exit(2,f'Workspace profile unavailable: {exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
