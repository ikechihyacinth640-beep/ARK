"""Read back exact public ARC Hive/Android CI evidence into the private ledger.

This is repository-related build/test verification. No token, dispatch, private
job payload, external action or model inference is sent to GitHub Actions.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import urllib.request
from hive import HiveError, utcnow, iso

REPO='ikechihyacinth640-beep/ARK'
WORKFLOWS={'hive':'.github/workflows/hive-ci.yml','android':'.github/workflows/android-build.yml'}
ROOT=Path(__file__).resolve().parent/'.ark-private'/'hive'/'ci'
SHA=re.compile(r'^[0-9a-f]{40}$')


def read_run(run_id:int, commit:str, workflow:str, *, opener=urllib.request.urlopen):
    if type(run_id) is not int or not 1<=run_id<10**18 or not SHA.fullmatch(commit) or workflow not in WORKFLOWS:
        raise ValueError('Provide exact run ID, 40-character commit and reviewed workflow')
    url=f'https://api.github.com/repos/{REPO}/actions/runs/{run_id}'
    req=urllib.request.Request(url,headers={'Accept':'application/vnd.github+json','User-Agent':'ARC-Hive-reviewed-CI'})
    try:
        with opener(req,timeout=20) as response: data=json.loads(response.read(256_000))
    except Exception:raise HiveError('Could not read that exact public GitHub Actions run') from None
    if (data.get('id')!=run_id or data.get('repository',{}).get('full_name')!=REPO
        or data.get('head_sha')!=commit or data.get('path')!=WORKFLOWS[workflow]
        or data.get('head_branch')!='main' or data.get('event') not in ('push','workflow_dispatch')):
        raise HiveError('Public run does not match the requested repository, reviewed workflow, commit and branch')
    status=data.get('status'); conclusion=data.get('conclusion')
    verified=status=='completed' and conclusion=='success'
    return {'source':'GitHub Actions public API','repository':REPO,'run_id':run_id,'commit':commit,'workflow':workflow,
            'status':status,'conclusion':conclusion,'verified_success':verified,
            'url':f'https://github.com/{REPO}/actions/runs/{run_id}','checked_at':iso(utcnow()),
            'scope':'CI run conclusion only; does not establish model accuracy or device behavior'}


def save_receipt(receipt, root=ROOT):
    if not receipt.get('verified_success'):raise HiveError('Do not record a pending or unsuccessful run as successful evidence')
    root=Path(root);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if root.is_symlink():raise HiveError('Unsafe receipt path')
    path=root/f"{receipt['workflow']}-{receipt['run_id']}.json"
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
    try:fd=os.open(path, flags,0o600)
    except FileExistsError:return 'already_recorded'
    with os.fdopen(fd,'w') as f:json.dump(receipt,f,indent=2); f.write('\n');f.flush();os.fsync(f.fileno())
    return 'saved'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run_id',type=int);p.add_argument('--commit',required=True);p.add_argument('--workflow',choices=WORKFLOWS,required=True);p.add_argument('--record',action='store_true',help='Save the verified receipt privately')
    a=p.parse_args()
    try:
        receipt=read_run(a.run_id,a.commit,a.workflow)
        if a.record: receipt['record']=save_receipt(receipt)
        print(json.dumps(receipt,indent=2))
    except (ValueError,HiveError) as e:p.exit(1,str(e)+'\n')

if __name__=='__main__':main()
