"""Install the reviewed Android command-line toolchain into private cloud storage.

No GUI, emulator, new account or payment; official SDK license applies. Downloads
are fixed to official HTTPS endpoints and checked against published digests.
"""
from __future__ import annotations
import argparse, hashlib, os, re, shutil, stat, subprocess, tempfile, zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
from android_demo import GRADLE_VERSION, GRADLE_SHA256
from android_workspace import ROOT, private_dir, toolchain, status
import json
from resource_scheduler import workload_lease

REPO='https://dl.google.com/android/repository/'
MAX_ARCHIVE=300*1024*1024


def fetch(url, path, max_bytes=MAX_ARCHIVE):
    if not url.startswith((REPO,'https://downloads.gradle.org/distributions/')): raise ValueError('Unknown official download URL.')
    subprocess.run(['/usr/bin/curl','--fail','--silent','--show-error','--location','--proto','=https','--proto-redir','=https','--connect-timeout','15','--max-time','300','--max-filesize',str(max_bytes),'-o',str(path),url],env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=True,timeout=310)
    if path.stat().st_size>max_bytes: raise RuntimeError('Download size limit exceeded.')


def hash_file(path, alg):
    with path.open('rb') as f: return hashlib.file_digest(f,alg).hexdigest()


def archive_install(path, dest, digest, algorithm):
    if hash_file(path,algorithm)!=digest.lower(): raise RuntimeError('Official archive checksum mismatch.')
    with zipfile.ZipFile(path) as z:
        infos=z.infolist()
        if sum(i.file_size for i in infos)>1024**3 or len(infos)>30000: raise RuntimeError('Archive extraction bound exceeded.')
        for i in infos:
            rel=Path(i.filename)
            if rel.is_absolute() or '..' in rel.parts or stat.S_ISLNK(i.external_attr>>16): raise RuntimeError('Unsafe archive member.')
        z.extractall(dest)
        for i in infos:
            if not i.is_dir(): (dest/i.filename).chmod(0o700 if (i.external_attr>>16)&0o111 else 0o600)


def android_archive(metadata):
    raw=metadata.read_bytes()
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper(): raise RuntimeError('Unexpected SDK metadata declaration.')
    root=ET.fromstring(raw)
    for p in root.iter():
        if p.tag.split('}')[-1]!='remotePackage' or p.get('path')!='cmdline-tools;12.0': continue
        for a in p.iter():
            if a.tag.split('}')[-1]!='archive': continue
            values={x.tag.split('}')[-1]:x.text for x in a.iter()}
            url=values.get('url') or ''; digest=values.get('checksum') or ''
            if values.get('host-os')=='linux' and re.fullmatch(r'commandlinetools-linux-\d+_latest\.zip',url) and re.fullmatch(r'[0-9a-fA-F]{40,64}',digest) and len(digest) in {40,64}: return url,digest,'sha1' if len(digest)==40 else 'sha256'
    raise RuntimeError('Pinned Android command-line tools 12.0 not found in official metadata.')


def install(*,approved=False,accept_sdk_license=False):
    if approved is not True: raise PermissionError('Explicit owner approval required.')
    if accept_sdk_license is not True: raise PermissionError('Read developer.android.com/studio and confirm the SDK licenses before installing.')
    with workload_lease('android_build',approved=True,timeout_seconds=5):
        sdk,gradle,jdk=toolchain()
        if not jdk: raise RuntimeError('Install a trusted JDK 17+ on the cloud host first (javac is absent).')
        dest=private_dir(ROOT/'toolchain'); home=private_dir(ROOT/'setup-home')
        env={'PATH':f'{jdk}/bin:/usr/bin:/bin','JAVA_HOME':str(jdk),'HOME':str(home),'LANG':'C.UTF-8'}
        with tempfile.TemporaryDirectory(dir=dest) as temp:
            tmp=Path(temp)
            if not gradle:
                zip_path=tmp/'gradle.zip'; fetch(f'https://downloads.gradle.org/distributions/gradle-{GRADLE_VERSION}-bin.zip',zip_path)
                archive_install(zip_path,tmp,GRADLE_SHA256,'sha256'); (tmp/f'gradle-{GRADLE_VERSION}').rename(dest/f'gradle-{GRADLE_VERSION}')
            if not sdk:
                sdk=private_dir(dest/'sdk'); cmd=sdk/'cmdline-tools/12.0/bin/sdkmanager'
                if not cmd.is_file():
                    meta=tmp/'repository.xml'; fetch(REPO+'repository2-1.xml',meta,32*1024*1024)
                    url,digest,algorithm=android_archive(meta); archive=tmp/'tools.zip'; fetch(REPO+url,archive)
                    archive_install(archive,tmp,digest,algorithm); private_dir(sdk/'cmdline-tools'); (tmp/'cmdline-tools').rename(sdk/'cmdline-tools/12.0')
                env.update({'ANDROID_HOME':str(sdk),'ANDROID_SDK_ROOT':str(sdk),'ANDROID_USER_HOME':str(home/'.android')})
                subprocess.run([str(cmd),f'--sdk_root={sdk}','--install','platforms;android-35','build-tools;35.0.0','platform-tools'],env=env,input='y\n'*20,text=True,check=True,timeout=600)
    return status()


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('command',choices=('status','install')); p.add_argument('--approve',action='store_true'); p.add_argument('--accept-sdk-license',action='store_true'); a=p.parse_args()
    try: print(json.dumps(status() if a.command=='status' else install(approved=a.approve,accept_sdk_license=a.accept_sdk_license),indent=2))
    except (RuntimeError,ValueError,PermissionError,OSError,subprocess.SubprocessError,ET.ParseError) as e: p.exit(1,f'Android setup: {e}\n')

if __name__=='__main__': main()
