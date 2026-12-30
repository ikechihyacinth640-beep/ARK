"""Owner-approved Android smoke build in a private local cloud workspace.

Only the reviewed, generated ARK demo is compiled. Dependencies come from the
pinned Android/Gradle repositories. This is not an arbitrary Gradle executor.
"""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, signal, subprocess, time, uuid, zipfile
from pathlib import Path
from android_demo import generate_demo, GRADLE_VERSION
from resource_scheduler import workload_lease, plan, managed_model_session

BASE = Path(__file__).resolve().parent
ROOT = BASE / '.ark-private' / 'android'
PACKAGE = 'org.ark.demo'
MAX_LOG = 4*1024*1024


def private_dir(path):
    p = Path(path).absolute()
    if any(x.is_symlink() for x in (p,*p.parents)): raise PermissionError('Unsafe workspace path.')
    p.mkdir(parents=True, exist_ok=True,mode=0o700); p.chmod(0o700)
    return p


def toolchain(root=ROOT):
    sdk = next((p for p in (Path(root)/'toolchain/sdk', Path('/usr/local/lib/android/sdk'), Path('/opt/android-sdk'), Path('/usr/local/android-sdk')) if (p/'platforms/android-35/android.jar').is_file() and (p/'build-tools/35.0.0/apksigner').is_file()), None)
    gradle = next((p for p in (Path(root)/'toolchain'/f'gradle-{GRADLE_VERSION}'/'bin/gradle', Path('/opt/gradle')/f'gradle-{GRADLE_VERSION}/bin/gradle') if p.is_file()), None)
    javac=shutil.which('javac', path='/usr/bin:/usr/local/bin:/bin'); java_home=Path(javac).resolve().parent.parent if javac else None
    # Codespaces ships versioned JDKs outside system PATH; Gradle 8.10.2 supports Java 21, not Java 25.
    codespace_jdks=Path('/home/codespace/java')
    if codespace_jdks.is_dir():
        installed=sorted((p for p in codespace_jdks.iterdir() if p.name.startswith(('17.','21.')) and (p/'bin/javac').is_file()),key=lambda p:(p.name.startswith('17.'),p.name),reverse=True)
        if installed: java_home=installed[0]
    # Existing runner's versioned JDK paths, not inherited arbitrary secrets.
    for p in (Path('/usr/lib/jvm/java-17-openjdk-amd64'),Path('/usr/lib/jvm/msopenjdk-17'),Path('/usr/lib/jvm/temurin-17-jdk-amd64')):
        if (p/'bin/javac').is_file(): java_home=p; break
    # Do not offer an incompatible JDK version. Read only its release metadata.
    if java_home:
        try:
            release=(java_home/'release').read_text(encoding='utf-8')
            if not any(f'JAVA_VERSION="{v}.' in release for v in ('17','18','19','20','21','22','23')): java_home=None
        except OSError: java_home=None
    return sdk,gradle,java_home


def status(root=ROOT):
    sdk,gradle,jdk=toolchain(root)
    return {'sdk35_ready':bool(sdk),'gradle_8_10_2_ready':bool(gradle),'jdk_available':bool(jdk),'adb_available':bool(sdk and (sdk/'platform-tools/adb').is_file()),'emulator_available':bool(sdk and (sdk/'emulator/emulator').is_file()),'route':'local reviewed demo; no GUI or emulator required','resource_plan':plan('android_build')}


def build_environment(root, job, sdk, jdk):
    home=private_dir(job/'home'); cache=private_dir(Path(root)/'gradle-home')
    return {'PATH':f'{jdk}/bin:/usr/bin:/bin','LANG':'C.UTF-8','HOME':str(home),'JAVA_HOME':str(jdk),'ANDROID_HOME':str(sdk),'ANDROID_SDK_ROOT':str(sdk),'ANDROID_USER_HOME':str(home/'.android'),'GRADLE_USER_HOME':str(cache)}


def run_checked(command, cwd, env, log, timeout=900):
    start=time.monotonic()
    with Path(log).open('xb') as output:
        os.chmod(log,0o600)
        proc=subprocess.Popen([str(x) for x in command],cwd=cwd,env=env,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
        try:
            while proc.poll() is None:
                if time.monotonic()-start>timeout or Path(log).stat().st_size>MAX_LOG: raise RuntimeError('Build exceeded time/output limit.')
                time.sleep(.3)
            if proc.returncode or Path(log).stat().st_size>MAX_LOG: raise RuntimeError(f'Build step failed (code {proc.returncode}); inspect the private build log.')
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired: os.killpg(proc.pid,signal.SIGKILL); proc.wait(timeout=5)


def verify_apk(apk, sdk, env):
    if not apk.is_file() or apk.is_symlink() or not 0 < apk.stat().st_size <= 50*1024*1024: raise RuntimeError('Missing or oversized debug APK.')
    with zipfile.ZipFile(apk) as z:
        if z.testzip() is not None or not {'AndroidManifest.xml','classes.dex'}.issubset(z.namelist()): raise RuntimeError('APK integrity failed.')
    tools=sdk/'build-tools/35.0.0'
    subprocess.run([str(tools/'apksigner'),'verify','--verbose',str(apk)],env=env,check=True,capture_output=True,timeout=30)
    badging=subprocess.run([str(tools/'aapt'),'dump','badging',str(apk)],env=env,check=True,capture_output=True,text=True,timeout=30).stdout
    perms=subprocess.run([str(tools/'aapt'),'dump','permissions',str(apk)],env=env,check=True,capture_output=True,text=True,timeout=30).stdout
    if f"package: name='{PACKAGE}'" not in badging or "sdkVersion:'23'" not in badging or "targetSdkVersion:'35'" not in badging or any('permission:' in line or 'uses-permission' in line for line in perms.splitlines()): raise RuntimeError('Unexpected package, SDK or manifest permission.')
    with apk.open('rb') as fh: digest=hashlib.file_digest(fh,'sha256').hexdigest()
    return {'status':'verified-debug-apk','package':PACKAGE,'bytes':apk.stat().st_size,'sha256':digest,'signature_verified':True,'permissions':0,'min_sdk':23,'target_sdk':35}


def build_demo(*,approved=False,root=ROOT):
    if approved is not True: raise PermissionError('Owner approval required.')
    sdk,gradle,jdk=toolchain(root)
    if not all((sdk,gradle,jdk)): raise RuntimeError('Android SDK 35, Gradle 8.10.2 and JDK are required. Run android_setup.py status.')
    with workload_lease('android_build',approved=True,timeout_seconds=5):
        base=private_dir(root); job=private_dir(base/'jobs'/uuid.uuid4().hex); project=generate_demo(job/'project')
        env=build_environment(root,job,sdk,jdk)
        command=[gradle,'--project-dir',project,'--no-daemon','--max-workers=1','--console=plain','-Dorg.gradle.jvmargs=-Xmx1536m -Dfile.encoding=UTF-8',':app:testDebugUnitTest',':app:lintDebug',':app:assembleDebug']
        run_checked(command,project,env,job/'build.log')
        apk=project/'app/build/outputs/apk/debug/app-debug.apk'; result=verify_apk(apk,sdk,env)
        result.update({'job_id':job.name,'apk_path':str(apk),'gradle_tasks':['testDebugUnitTest','lintDebug','assembleDebug'],'release_signed':False,'device_tested':False})
        (job/'report.json').write_text(json.dumps(result,indent=2),encoding='utf-8'); return result


def cycle_demo(*, approved=False, root=ROOT, context_tokens=4096, startup_timeout=300):
    """Plan, release managed inference, build, and reload to review evidence."""
    if approved is not True: raise PermissionError('Owner approval required.')
    from ark import adaptive_answer
    if not isinstance(startup_timeout,int) or not 1<=startup_timeout<=300: raise ValueError('Startup timeout must be between 1 and 300 seconds.')
    with managed_model_session(approved=True,context_tokens=context_tokens,startup_timeout=startup_timeout):
        planning=adaptive_answer('Outline a short verification checklist for the reviewed offline ARK Android demo. No commands or edits.',mode='fast')
    try:
        report=build_demo(approved=True,root=root)
    except (RuntimeError,OSError,subprocess.SubprocessError,PermissionError) as exc:
        report={'status':'build-not-verified','reason':str(exc)[:300]}
    evidence={k:v for k,v in report.items() if k not in {'apk_path','job_id'}}
    try:
        with managed_model_session(approved=True,context_tokens=context_tokens,startup_timeout=startup_timeout):
            review=adaptive_answer('Review the observed Android build evidence. Distinguish device testing, debug signature and build status. Do not claim more than evidence.',mode='fast',external_context=evidence)
    except (RuntimeError,OSError,subprocess.SubprocessError,PermissionError) as exc:
        review={'status':'review-not-verified','reason':str(exc)[:300]}
    return {'planning':planning,'build':report,'review':review,'local_workloads_sequential':True,'status':'complete' if report.get('status')=='verified-debug-apk' and review.get('status')!='review-not-verified' else 'partial'}


def main():
    p=argparse.ArgumentParser(description=__doc__); s=p.add_subparsers(dest='command',required=True); s.add_parser('status')
    for name in ('build-demo','cycle-demo'):
        b=s.add_parser(name); b.add_argument('--approve',action='store_true',required=True)
        if name=='cycle-demo': b.add_argument('--startup-timeout',type=int,default=300)
    a=p.parse_args()
    try: print(json.dumps(status() if a.command=='status' else build_demo(approved=a.approve) if a.command=='build-demo' else cycle_demo(approved=a.approve,startup_timeout=a.startup_timeout),indent=2,default=str))
    except (RuntimeError,ValueError,PermissionError,OSError,subprocess.SubprocessError) as exc: p.exit(1,f'Android workspace: {exc}\n')

if __name__=='__main__': main()
