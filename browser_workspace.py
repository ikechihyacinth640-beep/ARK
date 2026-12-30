"""Owner-only, public static browser observations. Untrusted page text is data.

No login, scripts, forms, clicks, downloads, redirects or persistent browser state.
Network requests are fetched separately, with DNS-pinned sockets and byte caps;
Chromium receives only bounded fulfilled responses for allowlisted GETs.
"""
from __future__ import annotations
import argparse
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import shutil
import ssl
import subprocess
import sys
import time
from urllib.parse import parse_qsl, urlsplit, urlunsplit
import uuid

ROOT = Path(__file__).resolve().parent / '.ark-private' / 'browser'
MAX_BODY = 2 * 1024 * 1024
MAX_TOTAL = 8 * 1024 * 1024
MAX_REQUESTS = 24
MAX_TEXT = 24_000
MAX_TIMEOUT = 30
STATIC_EXTENSIONS={'stylesheet': {'.css'}, 'image': {'.png','.jpg','.jpeg','.webp','.gif','.avif','.ico'}, 'font': {'.woff','.woff2'}}
STATIC_TYPES = {'stylesheet': {'text/css'}, 'image': {'image/png','image/jpeg','image/webp','image/gif','image/avif','image/x-icon'}, 'font': {'font/woff','font/woff2','application/font-woff'}}
HOST = re.compile(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$', re.ASCII)


def validate_url(url: str) -> str:
    if not isinstance(url, str) or not 1 <= len(url) <= 2048 or any(ord(c) < 33 or ord(c) > 126 for c in url) or '\\' in url:
        raise ValueError('Use one explicit ASCII public HTTP(S) URL, without whitespace.')
    p = urlsplit(url)
    if p.scheme not in {'https','http'} or not p.hostname or p.username is not None or p.password is not None or p.fragment:
        raise ValueError('Only HTTP(S) URLs with no credentials or fragment are accepted.')
    host = p.hostname.lower()
    if not HOST.fullmatch(host) or '.' not in host or host.endswith('.') or '..' in host or any(len(x)>63 or x.startswith('-') or x.endswith('-') for x in host.split('.')):
        raise ValueError('Only ordinary public DNS hostnames are accepted.')
    if not re.search(r'[a-z]', host.split('.')[-1]) or host.split('.')[-1] in {'local','localhost','internal','invalid','test','onion','home','lan','arpa'}:
        raise ValueError('Internal and literal IP hosts are forbidden.')
    if p.port not in (None,443 if p.scheme=='https' else 80):
        raise ValueError('Only standard HTTP(S) ports are accepted.')
    # Explicit user URL must not contain obvious credential-bearing query keys.
    if any(re.search(r'(?i)(?:token|api.?key|password|passwd|secret|signature|session|auth|credential|^sig$|^code$|^key$)', key) for key,_ in parse_qsl(p.query, keep_blank_values=True)):
        raise ValueError('Credential-bearing URLs are not accepted.')
    return urlunsplit((p.scheme, host, p.path or '/',p.query,''))


def public_ip(value: str) -> bool:
    try:
        ip=ipaddress.ip_address(value)
        return bool(ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified or getattr(ip, 'ipv4_mapped', None)))
    except ValueError:
        return False


def resolve_public(host: str, timeout: float = 5) -> str:
    # Subprocess prevents DNS from bypassing the parent wall-clock budget.
    cmd=[sys.executable,'-I','-c','import socket,sys,json; print(json.dumps(sorted(set(x[4][0] for x in socket.getaddrinfo(sys.argv[1],None,type=socket.SOCK_STREAM)))))',host]
    try:
        raw=subprocess.run(cmd, capture_output=True, check=True, timeout=timeout, env={'PATH':os.defpath}, text=True).stdout
        ips=json.loads(raw)
    except (OSError,subprocess.SubprocessError,ValueError) as exc:
        raise RuntimeError('DNS resolution failed or timed out.') from exc
    if not ips or not all(public_ip(ip) for ip in ips):
        raise PermissionError('DNS returned a non-public or prohibited address.')
    # Prefer IPv4; fail if none reachable rather than re-resolve.
    return next((ip for ip in ips if ':' not in ip),ips[0])


class PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout, tls):
        super().__init__(host, port, timeout=timeout)
        self.ip=ip; self.tls=tls
    def connect(self):
        sock=socket.create_connection((self.ip,self.port),self.timeout)
        try:
            self.sock=ssl.create_default_context().wrap_socket(sock,server_hostname=self.host) if self.tls else sock
        except Exception:
            sock.close(); raise


def fetch(url: str, ip: str, deadline: float, cap: int) -> tuple[int,dict,bytes]:
    if not public_ip(ip): raise PermissionError('Unsafe pinned address.')
    p=urlsplit(url); left=deadline-time.monotonic()
    if left <= 0 or cap <= 0: raise TimeoutError('Browser resource budget exhausted.')
    conn=PinnedHTTP(p.hostname,p.port or (443 if p.scheme=='https' else 80),ip,min(left,6),p.scheme=='https')
    try:
        conn.request('GET',p.path+('?' + p.query if p.query else ''),headers={'User-Agent':'ARK-Public-Reader/1.0','Accept-Encoding':'identity','Connection':'close'})
        resp=conn.getresponse()
        if not 200<=resp.status<300: raise RuntimeError(f'HTTP {resp.status}; redirects are not followed.')
        if resp.getheader('Content-Encoding','identity').lower()!='identity': raise RuntimeError('Compressed network bodies are not allowed.')
        length=resp.getheader('Content-Length')
        if length is not None and int(length)>cap: raise RuntimeError('Resource byte limit exceeded.')
        body=bytearray()
        while True:
            if time.monotonic()>=deadline: raise TimeoutError('Browser timed out.')
            chunk=resp.read(min(65536,cap+1-len(body)))
            if not chunk: break
            body.extend(chunk)
            if len(body)>cap: raise RuntimeError('Resource byte limit exceeded.')
        ctype=resp.getheader('Content-Type','').split(';',1)[0].strip().lower()
        if 'attachment' in resp.getheader('Content-Disposition','').lower(): raise RuntimeError('Downloads are forbidden.')
        return resp.status, {'content-type': resp.getheader('Content-Type',ctype), 'content-security-policy':"default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; script-src 'none'; connect-src 'none'; frame-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'",'x-content-type-options':'nosniff'},bytes(body)
    finally: conn.close()


class RoutePolicy:
    def __init__(self,url,ip,deadline,fetcher=fetch):
        self.url=url; self.origin=urlsplit(url)[:2]; self.ip=ip; self.deadline=deadline; self.fetcher=fetcher
        self.count=0; self.total=0; self.blocked=0; self.main_error=None; self.main_seen=False
    def __call__(self,route):
        request=route.request
        is_main=request.resource_type=='document' and request.is_navigation_request()
        try:
            normalized=validate_url(request.url)
            if request.method!='GET' or urlsplit(normalized)[:2]!=self.origin: raise PermissionError('Blocked cross-origin or non-GET request.')
            if is_main:
                if self.main_seen or normalized!=self.url: raise PermissionError('Navigation/redirect blocked.')
                self.main_seen=True
                allowed={'text/html','application/xhtml+xml','text/plain'}
            else:
                allowed=STATIC_TYPES.get(request.resource_type,set())
                if not allowed: raise PermissionError('Resource type blocked.')
                parsed=urlsplit(normalized)
                if parsed.query or Path(parsed.path).suffix.lower() not in STATIC_EXTENSIONS[request.resource_type]: raise PermissionError('Only query-free static asset paths are allowed.')
            if self.count>=MAX_REQUESTS or self.total>=MAX_TOTAL or time.monotonic()>=self.deadline: raise RuntimeError('Resource budget exhausted.')
            self.count+=1
            status,headers,body=self.fetcher(normalized,self.ip,self.deadline,min(MAX_BODY,MAX_TOTAL-self.total))
            self.total+=len(body)
            if headers.get('content-type','').split(';',1)[0].strip().lower() not in allowed: raise RuntimeError('Disallowed content type.')
            route.fulfill(status=status,headers=headers,body=body)
        except Exception as exc:
            self.blocked+=1
            if is_main and request.url==self.url: self.main_error=type(exc).__name__ + ': browser navigation could not be completed.'
            route.abort('blockedbyclient')


def _private_root(root: Path) -> Path:
    if any(p.is_symlink() for p in (root,*root.parents)): raise PermissionError('Symlink output roots forbidden.')
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    root.chmod(0o700)
    return root


def _observe(url: str, screenshot: bool, timeout: int, root: Path) -> dict:
    from playwright.sync_api import sync_playwright
    deadline=time.monotonic()+timeout
    ip=resolve_public(urlsplit(url).hostname,min(timeout,5))
    policy=RoutePolicy(url,ip,deadline)
    def remaining(): return max(1,int((deadline-time.monotonic())*1000))
    with sync_playwright() as p:
        # Do not disable the Chromium sandbox. Chromium direct HTTP egress is
        # also disabled; browser requests can only be fulfilled by RoutePolicy.
        installed=Path(p.chromium.executable_path)
        executable=None if installed.exists() else shutil.which('chromium') or shutil.which('chromium-browser')
        browser=p.chromium.launch(executable_path=executable,headless=True,chromium_sandbox=True,timeout=remaining(),args=['--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND','--disable-background-networking','--disable-component-update','--disable-extensions','--disable-sync','--disable-features=Prerender2,SpeculationRulesPrefetch,MediaRouter','--renderer-process-limit=1','--disable-gpu'],env={'PATH':os.defpath,'HOME':str(root)})
        try:
            context=browser.new_context(java_script_enabled=False,accept_downloads=False,service_workers='block',viewport={'width':1280,'height':720},permissions=[])
            context.route('**/*',policy)
            page=context.new_page()
            context.on('page',lambda new_page: new_page.close() if new_page is not page else None)
            page.on('download',lambda download: download.cancel())
            page.on('dialog',lambda dialog: dialog.dismiss())
            page.goto(url,wait_until='domcontentloaded',timeout=remaining())
            if policy.main_error or page.url!=url: raise RuntimeError(policy.main_error or 'Page navigated away from approved URL.')
            # Browser DOM evaluation is trusted fixed observer code, not site JS.
            info=page.locator('body').evaluate('(e) => ({text:(e.innerText || "").slice(0,24001), title:document.title.slice(0,512)})',timeout=remaining())
            result={'url':url,'title':info['title'],'text':info['text'][:MAX_TEXT], 'text_truncated':len(info['text'])>MAX_TEXT,'untrusted_page_content':True,'requests':policy.count,'blocked':policy.blocked,'bytes':policy.total,'mode':'static-read-only','screenshots':[]}
            if screenshot:
                image_path=root/(uuid.uuid4().hex+'.png')
                image=page.screenshot(type='png',full_page=False,timeout=remaining(),animations='disabled')
                if len(image)>MAX_BODY: raise RuntimeError('Screenshot byte limit exceeded.')
                fd=os.open(image_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                with os.fdopen(fd,'wb') as out: out.write(image)
                result['screenshots']=[str(image_path)]
            return result
        finally: browser.close()


def browse(url: str, *, screenshot: bool=False, timeout: int=20, private_root: Path|None=None) -> dict:
    """Explicit owner-selected URL only. Caller must not expose to model tools."""
    url=validate_url(url)
    if not isinstance(timeout,int) or not 5<=timeout<=MAX_TIMEOUT: raise ValueError('Timeout must be 5–30 seconds.')
    root=_private_root(Path(private_root or ROOT))
    # Separate process bounds wall time and keeps browser environment free of
    # inherited service credentials. Failed browser launches do not fall back.
    env={'PATH':os.defpath,'HOME':str(root),'PYTHONNOUSERSITE':'1'}
    # Respect the installed browser location but not unrelated environment.
    if os.environ.get('PLAYWRIGHT_BROWSERS_PATH'): env['PLAYWRIGHT_BROWSERS_PATH']=os.environ['PLAYWRIGHT_BROWSERS_PATH']
    elif (Path.home()/'.cache/ms-playwright').exists(): env['PLAYWRIGHT_BROWSERS_PATH']=str(Path.home()/'.cache/ms-playwright')
    cmd=[sys.executable,str(Path(__file__).resolve()),'--worker',url,'--timeout',str(timeout),'--root',str(root)]
    if screenshot: cmd.append('--screenshot')
    import signal
    proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,start_new_session=True)
    try: stdout,_=proc.communicate(timeout=timeout+3)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid,signal.SIGKILL); proc.communicate(); raise RuntimeError('Browser hard timeout; stopped worker.')
    if proc.returncode: raise RuntimeError('Static browser unavailable or navigation blocked. Check installed Chromium, sandbox, public URL and network access.')
    return json.loads(stdout)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url'); parser.add_argument('--screenshot',action='store_true'); parser.add_argument('--timeout',type=int,default=20)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); parser.add_argument('--root',type=Path,default=ROOT,help=argparse.SUPPRESS)
    args=parser.parse_args()
    try:
        if args.worker:
            import resource
            resource.setrlimit(resource.RLIMIT_CPU,(args.timeout,args.timeout+2)); resource.setrlimit(resource.RLIMIT_CORE,(0,0))
            if not 5<=args.timeout<=MAX_TIMEOUT: raise ValueError('Invalid timeout.')
            result=_observe(validate_url(args.url),args.screenshot,args.timeout,_private_root(args.root))
        else: result=browse(args.url,screenshot=args.screenshot,timeout=args.timeout)
        print(json.dumps(result,ensure_ascii=True))
    except Exception as exc:
        print(type(exc).__name__+': '+('Browser observation failed closed.' if args.worker else str(exc)),file=sys.stderr)
        sys.exit(1)

if __name__=='__main__': main()
