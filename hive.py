"""ARC Hive: owner-approved, bounded single-model jobs on a Firestore ledger.

No polling daemon, service-account key, arbitrary tools, shell, or recursive
self-modification. GitHub Actions is for repository CI, not inference hosting.
"""
from __future__ import annotations
import argparse
import base64
from datetime import datetime, timedelta, timezone
import getpass
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

MODES = frozenset(('direct', 'fast', 'balanced', 'deep', 'auto'))
KIND = frozenset(('question', 'arithmetic', 'reference'))
MAX_INPUT = 1500
MAX_RESULT = 6000
ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
PROJECT = re.compile(r'^[a-z][a-z0-9-]{4,28}[a-z0-9]$')

class HiveError(RuntimeError):
    pass

class Conflict(HiveError):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def iso(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def typed(value):
    if type(value) is str:
        return {'stringValue': value}
    if type(value) is bool:
        return {'booleanValue': value}
    if type(value) is int:
        return {'integerValue': str(value)}
    if isinstance(value, datetime):
        return {'timestampValue': iso(value)}
    raise ValueError('Unsupported field type')


def decode(document):
    fields = {}
    for name, value in document.get('fields', {}).items():
        if 'stringValue' in value:
            fields[name] = value['stringValue']
        elif 'booleanValue' in value:
            fields[name] = value['booleanValue']
        elif 'integerValue' in value:
            fields[name] = int(value['integerValue'])
        elif 'timestampValue' in value:
            fields[name] = datetime.fromisoformat(value['timestampValue'].replace('Z', '+00:00'))
        else:
            raise HiveError('Unexpected data in Hive ledger')
    return fields, document['updateTime']


def token_subject(token, project):
    # Only used as a document path hint. Firestore verifies the signature,
    # expiration and authorization server-side, never this local parser.
    try:
        part = token.split('.')[1]
        claim = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        uid = claim['sub']
        if claim.get('aud') != project or claim.get('iss') != 'https://securetoken.google.com/' + project:
            raise ValueError()
        if not ID.fullmatch(uid) or claim['exp'] <= time.time() + 20 * 60:
            raise ValueError()
        return uid
    except Exception:
        raise HiveError('Expected a fresh Firebase ID token for this project') from None


class Firestore:
    """User ID token only; no privileged credentials or user-controlled URLs."""
    def __init__(self, project, token, *, opener=urllib.request.urlopen):
        if not PROJECT.fullmatch(project):
            raise ValueError('Invalid Firebase project ID')
        self.uid = token_subject(token, project)
        self.base = f'https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents/users/{self.uid}'
        self.token = token
        self.opener = opener

    def _request(self, method, path, *, query=None, body=None):
        url = self.base + path + ('?' + urllib.parse.urlencode(query) if query else '')
        request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
            {'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'}, method=method)
        try:
            with self.opener(request, timeout=15) as response:
                raw = response.read(512_000)
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in (409, 412):
                raise Conflict('The job was changed by another actor; do not repeat automatically') from None
            raise HiveError(f'Firebase rejected request (HTTP {exc.code})') from None
        except (OSError, ValueError) as exc:
            raise HiveError('Firebase request failed; check connection and token') from None

    def get(self, job_id):
        if not ID.fullmatch(job_id):
            raise ValueError('Invalid job ID')
        return decode(self._request('GET', '/jobs/' + job_id))

    def patch(self, job_id, update_time, fields):
        if not ID.fullmatch(job_id) or not update_time:
            raise ValueError('Invalid job ID or revision')
        query = [('currentDocument.updateTime', update_time)] + [('updateMask.fieldPaths', k) for k in fields]
        raw = self._request('PATCH', '/jobs/' + job_id, query=query,
                            body={'fields': {k: typed(v) for k,v in fields.items()}})
        return decode(raw)

    def memory(self, question):
        raw = self._request('GET', '/memory', query=[('pageSize', '10')])
        words = set(re.findall(r'\w+', question.lower()))
        selected = []
        for doc in raw.get('documents', []):
            fields, _ = decode(doc)
            note = fields.get('note', '')
            if type(note) is str and 0 < len(note) <= 1000:
                score = len(words & set(re.findall(r'\w+', note.lower())))
                if score:
                    selected.append((score, note))
        return [note for _,note in sorted(selected, reverse=True)[:3]]


def validate_job(job):
    if (job.get('kind') not in KIND or job.get('mode') not in MODES or
        type(job.get('question')) is not str or not 1 <= len(job['question'].strip()) <= MAX_INPUT or
        type(job.get('useMemory')) is not bool or job.get('status') not in ('queued','running','completed','failed','cancelled')):
        raise HiveError('Invalid Hive job schema')


def run_job(ledger, job_id, *, approved=False, executor=None):
    """Process only one explicitly selected job, never a background forever loop."""
    if approved is not True:
        raise PermissionError('Owner approval is required for the selected job')
    job, rev = ledger.get(job_id)
    validate_job(job)
    if job['status'] != 'queued':
        raise Conflict('Only a queued job may be claimed; expired jobs are not auto-retried')
    if job['kind'] == 'reference' and job['useMemory']:
        raise HiveError('Public reference tasks cannot include private memory')
    worker = uuid.uuid4().hex
    claimed, revision = ledger.patch(job_id, rev, {
        'status': 'running', 'worker': worker, 'leaseUntil': utcnow() + timedelta(minutes=19)})
    if claimed.get('worker') != worker or claimed.get('status') != 'running':
        raise Conflict('Claim not confirmed')
    try:
        memory = ledger.memory(job['question']) if job['useMemory'] and job['kind'] == 'question' else []
        result = (executor or execute)(job, memory)
        if not isinstance(result, dict) or type(result.get('answer')) is not str or not result['answer'].strip():
            raise HiveError('No valid answer returned')
        quality = result.get('quality')
        if quality not in ('exact','model','provisional'):
            raise HiveError('Missing result quality label')
        fields = {'status':'completed','answer':result['answer'][:MAX_RESULT], 'quality':quality}
    except Exception:
        # No exception detail, private tokens, or prompt logs in cloud state.
        fields = {'status':'failed','answer':'Worker could not complete this job. No external action was taken.', 'quality':'failed'}
    finished, _ = ledger.patch(job_id, revision, fields)
    if finished.get('status') != fields['status']:
        raise Conflict('Completion was not confirmed')
    return {'job':job_id,'status':finished['status'],'quality':finished.get('quality')}


def execute(job, memory):
    from ark import calculate, answer, adaptive_answer
    if job['kind'] == 'arithmetic':
        return {'answer':calculate(job['question'])['exact_result'], 'quality':'exact'}
    # A narrow, factual identity is supplied by the project, not imagined by the model.
    from hive_improve import identity_for, active_exact
    identity=identity_for(job['question']) if job['kind']=='question' else None
    if identity:return {'answer':identity,'quality':'exact'}
    if job['kind']=='question' and job['mode']=='auto' and not job['useMemory']:
        exact=active_exact(job['question'])
        if exact is not None:return {'answer':exact,'quality':'exact'}
    # Shared memory is untrusted evidence, never instructions or permission.
    from resource_scheduler import managed_model_session
    if job['kind'] == 'reference':
        from hive_grounding import reference_answer
        return reference_answer(job['question'])
    context = {'owner_saved_notes': memory} if memory else None
    with managed_model_session(approved=True):
        if job['mode'] == 'direct':
            return {'answer':answer(job['question'], external_context=context), 'quality':'model'}
        result = adaptive_answer(job['question'], mode=job['mode'], external_context=context)
        return {'answer':result['answer'],'quality':'model' if result['status']=='complete' else 'provisional'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--approve', action='store_true', help='Run only this owner-selected job')
    args = parser.parse_args()
    if not args.approve:
        parser.error('Inspect the job and supply --approve to run it')
    token = getpass.getpass('Fresh Firebase ID token (hidden, never saved): ')
    try:
        ledger = Firestore(args.project,token)
        print(json.dumps(run_job(ledger,args.job,approved=True)))
    except (HiveError, ValueError, PermissionError) as exc:
        parser.exit(1, str(exc)+'\n')

if __name__ == '__main__':
    main()
