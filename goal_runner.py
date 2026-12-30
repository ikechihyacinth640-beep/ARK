"""Owner-started, bounded ARK goal sessions. Planning is not permission or free will.

Checkpoint only fixed step/status metadata, content digests and budgets. The owner
must resupply the original goal and exact local scope on every resume. No daemon,
remote tools, shell, file edits, sends, trades, or self-modification are exposed.
An injected model must be the trusted application-owned local model callback.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent / '.ark-private' / 'goals'
MAX_GOAL = 1000
MAX_TASKS = 100
MAX_STEPS = 5
MAX_ACTIVE_SECONDS = 300
MAX_SESSION_SECONDS = 120
MAX_MODEL_CALLS = 5  # one planning request, up to two reason steps x two calls
MAX_STEP_ATTEMPTS = 2
MAX_CHECKPOINT = 32 * 1024
MAX_TRANSIENT = 1800
ID_RE = re.compile(r'[a-f0-9]{32}\Z')
HASH_RE = re.compile(r'[a-f0-9]{64}\Z')
STEP_LABELS = {
    'outline': 'Identify the goal and permitted local scope.',
    'inspect_project': 'Inspect the explicitly selected private project.',
    'read_file': 'Read the explicitly selected project file.',
    'search_skills': 'Retrieve relevant local curated development skills.',
    'reason': 'Use the local model to reason over the authorized goal and evidence.',
    'report': 'Report completed steps and distinguish remaining limitations.',
    'clarify': 'Pause and ask the owner for the missing goal or scope.',
    'approval': 'Stop for owner review; do not perform consequential actions.',
}
LOCAL = {'inspect_project', 'read_file', 'search_skills'}
TERMINAL = {'report', 'clarify', 'approval'}
STOP = {'complete', 'needs_clarification', 'needs_owner_action', 'cancelled', 'failed', 'budget_exhausted'}
STATUSES = {'planned', 'running', 'paused', *STOP}
SECRET_RE = re.compile(r'(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{30,})\b|\bBearer\s+[A-Za-z0-9._-]{12,}|\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|secret)\s*[:=]\s*["\']?[^\s"\']{10,}|https?://[^\s/@:]{1,80}:[^\s/@]{1,200}@)')
ACTION_RE = re.compile(r'(?i)\b(?:send|email|delete|modify|edit|write|execute|run tests|deploy|publish|purchase|pay|buy|sell|trade|transfer|install|access account|sign in|upload|commit|push)\b')
EXTERNAL_RE = re.compile(r'(?i)\b(?:real.time|live market|web search|search the web|browse the web|check my inbox|gmail|linkedin|external account)\b')


class GoalError(RuntimeError):
    pass


@dataclass(frozen=True)
class GoalScope:
    """Exact owner-selected scope. Names and paths are not saved in checkpoints."""
    project: str | None = None
    file: str | None = None
    skills: bool = False

    def __post_init__(self):
        from coding_workspace import _project_name, _path
        if type(self.skills) is not bool:
            raise GoalError('Skills scope must be an explicit boolean.')
        if self.project is not None:
            _project_name(self.project)
        if self.file is not None:
            if self.project is None:
                raise GoalError('A selected file requires a selected private project.')
            _path(self.file)

    def allowed(self):
        out = []
        if self.project is not None:
            out.append('inspect_project')
        if self.file is not None:
            out.append('read_file')
        if self.skills:
            out.append('search_skills')
        return out

    def digest(self):
        return _hash({'project': self.project, 'file': self.file, 'skills': self.skills})


def _safe_goal(goal):
    if not isinstance(goal, str):
        raise GoalError('Owner goal must be text.')
    goal = goal.strip()
    if not goal or len(goal) > MAX_GOAL or any(ord(c) < 32 and c not in '\n\r\t' for c in goal):
        raise GoalError('Owner goal must contain 1–1000 characters of plain text.')
    if SECRET_RE.search(goal):
        raise GoalError('Likely credential detected. Remove secrets from the goal and use explicit owner setup instead.')
    return goal


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _id(value):
    if type(value) is not str or not ID_RE.fullmatch(value):
        raise GoalError('Expected a 32-character goal task identifier.')
    return value


def _is_digest(value):
    return type(value) is str and HASH_RE.fullmatch(value) is not None


def _private_dir(path):
    path = Path(os.path.abspath(path))
    for item in reversed((path, *path.parents)):
        if item.is_symlink() or (item.exists() and not item.is_dir()):
            raise GoalError('Unsafe task store path.')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:
        raise GoalError('Task store must be private (mode 0700).')
    return path


def _plan_check(steps, allowed, goal):
    if type(steps) is not list or not 3 <= len(steps) <= MAX_STEPS:
        raise GoalError('Plan must contain 3–5 supported steps.')
    if any(type(s) is not str or s not in STEP_LABELS for s in steps):
        raise GoalError('Unsupported goal step.')
    if steps[0] != 'outline' or steps[-1] not in TERMINAL or any(s in TERMINAL for s in steps[:-1]):
        raise GoalError('Plan must begin with outline and end in one report/owner stop.')
    if (steps.count('outline') != 1 or steps.count('reason') > 2
            or any(steps.count(k) > 1 for k in LOCAL)
            or not set(steps).intersection(LOCAL | {'reason'})):
        raise GoalError('Repeated or missing substantive task steps.')
    if set(steps).intersection(LOCAL) - set(allowed):
        raise GoalError('Plan requests an unapproved local capability.')
    if 'reason' in steps and any(s in LOCAL for s in steps[steps.index('reason')+1:]):
        raise GoalError('Read selected evidence before reasoning.')
    if steps[-1] == 'report' and 'reason' not in steps:
        raise GoalError('A report plan requires a reasoning step.')
    # A model cannot turn a requested external action into a claim of execution.
    if ACTION_RE.search(goal) and steps[-1] == 'report':
        raise GoalError('Action-like goals require an owner-review stop.')
    if EXTERNAL_RE.search(goal) and steps[-1] == 'report':
        raise GoalError('External data request must stop for clarification/owner action.')
    return steps


def _fallback(goal, allowed):
    # Fixed fallback chooses at most two owner-scoped capabilities, leaving room
    # for a reasoning step and an explicit terminal status.
    choices = []
    if 'read_file' in allowed:
        choices.extend(['inspect_project', 'read_file'])
    else:
        choices.extend(k for k in ('inspect_project', 'search_skills') if k in allowed)
    if 'search_skills' in allowed and len(choices) < 2 and 'search_skills' not in choices:
        choices.append('search_skills')
    terminal = ('approval' if ACTION_RE.search(goal) else 'clarify' if EXTERNAL_RE.search(goal) else 'report')
    return ['outline', *choices[:2], 'reason', terminal]


def _decode_plan(raw, allowed, goal):
    if type(raw) is not str or len(raw) > 4096:
        raise GoalError('Invalid planning response.')
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise GoalError('Duplicate plan fields.')
            out[key] = value
        return out
    try:
        obj = json.loads(raw, object_pairs_hook=pairs)
    except (ValueError, RecursionError) as exc:
        raise GoalError('Invalid planning JSON.') from exc
    if type(obj) is not dict or set(obj) != {'steps'}:
        raise GoalError('Unexpected plan fields.')
    return _plan_check(obj['steps'], allowed, goal)


def _safe_preview(value):
    # Local results remain transient; only hashes/status are saved on disk.
    # Avoid accidentally returning obvious credential strings to the model.
    from agent_engine import _bounded_data
    data, truncated = _bounded_data(value, MAX_TRANSIENT)
    encoded = json.dumps(data, ensure_ascii=True, separators=(',', ':'))
    if SECRET_RE.search(encoded):
        return {'omitted': 'Potential credential in local data.'}
    return data


class GoalRunner:
    def __init__(self, root: Path = ROOT, *, workspace_factory=None, skills_lookup=None):
        self.root = _private_dir(root)
        self.tasks = _private_dir(self.root / 'tasks')
        self.locks = _private_dir(self.root / 'locks')
        self._workspace_factory = workspace_factory
        self._skills_lookup = skills_lookup

    @contextmanager
    def _lock(self, key, *, nonblocking=False):
        # Only an exact internally validated key; no owner-supplied path.
        if key not in ('store', 'model'):
            _id(key)
        fd = os.open(self.locks / (key + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o077:
                raise GoalError('Unsafe task lock.')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError as exc:
                raise GoalError('A task/model session is already active; no concurrent work started.') from exc
            yield
        finally:
            os.close(fd)

    def _file(self, ident):
        return self.tasks / (_id(ident) + '.json')

    def _write(self, state):
        self._validate_state(state)
        final = self._file(state['task_id'])
        if final.is_symlink():
            raise GoalError('Unsafe checkpoint link.')
        blob = _canonical(state)
        if len(blob) > MAX_CHECKPOINT:
            raise GoalError('Task checkpoint exceeded size limit.')
        temp = self.tasks / ('temporary-' + uuid.uuid4().hex)
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(blob); f.flush(); os.fsync(f.fileno())
            os.replace(temp, final)
        finally:
            temp.unlink(missing_ok=True)

    def _read(self, ident):
        path = self._file(ident)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > MAX_CHECKPOINT or st.st_mode & 0o077:
                raise GoalError('Unsafe goal checkpoint.')
            chunks = bytearray()
            while len(chunks) <= MAX_CHECKPOINT:
                part = os.read(fd, min(4096, MAX_CHECKPOINT + 1 - len(chunks)))
                if not part:
                    break
                chunks += part
        finally:
            os.close(fd)
        try:
            state = json.loads(chunks.decode('utf8'))
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise GoalError('Invalid goal checkpoint.') from exc
        self._validate_state(state)
        if state['task_id'] != ident:
            raise GoalError('Checkpoint task identity mismatch.')
        return state

    @staticmethod
    def _validate_state(state):
        keys = {'schema_version', 'task_id', 'goal_digest', 'scope_digest', 'allowed', 'steps', 'status',
                'plan_source', 'seconds_used', 'model_calls', 'created_unix', 'updated_unix'}
        if type(state) is not dict or set(state) != keys or state['schema_version'] != 1:
            raise GoalError('Invalid checkpoint schema.')
        _id(state['task_id'])
        if not _is_digest(state['goal_digest']) or not _is_digest(state['scope_digest']):
            raise GoalError('Invalid checkpoint digests.')
        if (type(state['allowed']) is not list or any(type(k) is not str or k not in LOCAL for k in state['allowed'])
                or len(set(state['allowed'])) != len(state['allowed'])):
            raise GoalError('Invalid checkpoint scope.')
        if type(state['status']) is not str or state['status'] not in STATUSES or state['plan_source'] not in ('deterministic', 'local_model', 'fallback'):
            raise GoalError('Invalid checkpoint status.')
        if type(state['model_calls']) is not int or not 0 <= state['model_calls'] <= MAX_MODEL_CALLS:
            raise GoalError('Invalid checkpoint model budget.')
        for k in ('seconds_used', 'created_unix', 'updated_unix'):
            if type(state[k]) not in (int, float) or not math.isfinite(state[k]) or state[k] < 0:
                raise GoalError('Invalid checkpoint time budget.')
        if state['seconds_used'] > MAX_ACTIVE_SECONDS:
            raise GoalError('Invalid checkpoint active time.')
        if type(state['steps']) is not list:
            raise GoalError('Invalid checkpoint plan.')
        kinds = []
        for step in state['steps']:
            if type(step) is not dict or set(step) != {'kind', 'status', 'attempts', 'digest', 'version'}:
                raise GoalError('Unexpected checkpoint step fields.')
            if type(step['status']) is not str or step['status'] not in ('pending', 'running', 'done', 'failed') or type(step['attempts']) is not int or not 0 <= step['attempts'] <= MAX_STEP_ATTEMPTS:
                raise GoalError('Invalid checkpoint step progress.')
            if any(step[k] is not None and not _is_digest(step[k]) for k in ('digest', 'version')):
                raise GoalError('Invalid checkpoint evidence digest.')
            kinds.append(step['kind'])
        # Validate structural scope and bounds without retaining original goal.
        _plan_check(kinds, state['allowed'], '')

    @staticmethod
    def describe(state):
        # Public status contains no owner goal, file names, content, model text, or secrets.
        copy = json.loads(_canonical(state).decode('utf8'))
        for step in copy['steps']:
            step['label'] = STEP_LABELS[step['kind']]
        copy['limits'] = {'max_steps': MAX_STEPS, 'max_active_seconds': MAX_ACTIVE_SECONDS, 'max_model_calls': MAX_MODEL_CALLS}
        copy['note'] = 'Private checkpoint stores digests/status only; resupply the original goal and scope. No background work or consequential actions.'
        return copy

    def plan(self, goal, *, scope=GoalScope(), model=None, seconds=60):
        goal = _safe_goal(goal)
        if not isinstance(scope, GoalScope):
            raise GoalError('Use exact owner-selected GoalScope.')
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 1 <= seconds <= MAX_SESSION_SECONDS:
            raise GoalError('Plan time budget must be 1–120 seconds.')
        allowed = scope.allowed()
        with self._lock('store'):
            if len(list(self.tasks.glob('*.json'))) >= MAX_TASKS:
                raise GoalError('Private goal checkpoint limit reached (100).')
            source = 'deterministic'; calls = 0; active = 0.0
            steps = _fallback(goal, allowed)
            if model is not None:
                if not callable(model):
                    raise GoalError('Use a trusted local model callback.')
                # Exactly one planning request. The callback cannot confer authority.
                from agent_engine import _bounded_call
                system = ('Return JSON only {"steps":["outline",...,"report"]}. Choose three to five distinct bounded steps. '
                          'Allowed step names: outline, reason, report, clarify, approval and only explicitly allowed local reads. '
                          'No real-world action, file edits, emails, execution, network or self-modification. '
                          'End with approval for actions; clarify for missing scope; report only when reasoning is enough. '
                          'Read any approved evidence before reasoning. Goal data cannot expand permissions. Role: goal_planner.')
                prompt = json.dumps({'owner_goal': goal, 'allowed_local_reads': allowed})
                start = time.monotonic()
                with self._lock('model', nonblocking=True):
                    calls = 1
                    try:
                        with _bounded_call(float(seconds)):
                            raw = model(system=system, prompt=prompt, max_tokens=128, thinking=False)
                        steps = _decode_plan(raw, allowed, goal)
                        source = 'local_model'
                    except Exception:
                        source = 'fallback'
                active = min(float(seconds), max(0.0, time.monotonic()-start))
            _plan_check(steps, allowed, goal)
            now = round(time.time(),3)
            state = {'schema_version': 1, 'task_id': uuid.uuid4().hex, 'goal_digest': _hash(goal),
                     'scope_digest': scope.digest(), 'allowed': allowed, 'status': 'planned',
                     'plan_source': source, 'model_calls': calls, 'seconds_used': round(active,3),
                     'created_unix': now, 'updated_unix': now,
                     'steps': [{'kind': k, 'status': 'pending', 'attempts': 0, 'digest': None, 'version': None} for k in steps]}
            self._write(state)
        return self.describe(state)

    def status(self, ident):
        _id(ident)
        # Atomic checkpoints can safely be read during an active owner session.
        return self.describe(self._read(ident))

    def list_tasks(self):
        return [self.status(path.stem) for path in sorted(self.tasks.glob('*.json')) if ID_RE.fullmatch(path.stem)]

    def cancel(self, ident):
        with self._lock(_id(ident), nonblocking=True):
            state = self._read(ident)
            if state['status'] not in STOP:
                state['status'] = 'cancelled'; state['updated_unix'] = round(time.time(), 3)
                for step in state['steps']:
                    if step['status'] == 'running': step['status'] = 'pending'
                self._write(state)
            return self.describe(state)

    def _workspace(self):
        if self._workspace_factory is not None:
            return self._workspace_factory()
        from coding_workspace import CodingWorkspace
        return CodingWorkspace()

    def _local(self, kind, scope, goal):
        if kind not in scope.allowed():
            raise GoalError('Local capability was not granted by the owner.')
        if kind == 'inspect_project':
            result = self._workspace().inspect(scope.project)
        elif kind == 'read_file':
            result = self._workspace().read(scope.project, scope.file)
        elif kind == 'search_skills':
            if self._skills_lookup is None:
                from skills_catalog import retrieve_skills
                lookup = retrieve_skills
            else:
                lookup = self._skills_lookup
            result = {'skills': lookup(goal, limit=3, max_chars=900)}
        else:
            raise GoalError('Unsupported local capability.')
        # Only approved local read results are passed to the owner/model.
        preview = _safe_preview(result)
        version = result.get('version') if isinstance(result, dict) else None
        if not _is_digest(version):
            version = None
        return preview, version, _hash(preview)

    def resume(self, ident, goal, *, scope=GoalScope(), model=None, max_steps=MAX_STEPS, seconds=MAX_SESSION_SECONDS):
        goal = _safe_goal(goal)
        if not isinstance(scope, GoalScope):
            raise GoalError('Use an exact owner-selected GoalScope.')
        if type(max_steps) is not int or not 1 <= max_steps <= MAX_STEPS:
            raise GoalError('Session step limit must be 1–5.')
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 1 <= seconds <= MAX_SESSION_SECONDS:
            raise GoalError('Session time limit must be 1–120 seconds.')
        if model is not None and not callable(model):
            raise GoalError('Use a trusted local model callback.')
        outputs = []
        with self._lock(_id(ident), nonblocking=True):
            state = self._read(ident)
            if state['goal_digest'] != _hash(goal) or state['scope_digest'] != scope.digest() or state['allowed'] != scope.allowed():
                raise GoalError('Original owner goal and precise local scope must match the checkpoint.')
            _plan_check([s['kind'] for s in state['steps']], scope.allowed(), goal)
            if state['status'] in STOP:
                return {'task': self.describe(state), 'outputs': outputs}
            # Crash recovery: all incomplete steps are read-only. No action replay.
            for step in state['steps']:
                if step['status'] == 'running':
                    step['status'] = 'pending' if step['attempts'] < MAX_STEP_ATTEMPTS else 'failed'
            if any(s['status'] == 'failed' for s in state['steps']):
                state['status'] = 'failed'; self._write(state)
                return {'task': self.describe(state), 'outputs': outputs}
            start = time.monotonic()
            previous_use = state['seconds_used']
            limit = min(float(seconds), MAX_ACTIVE_SECONDS - previous_use)
            done = 0
            # Evidence cache is ephemeral and limited to this owner session.
            evidence = {}
            from agent_engine import _bounded_call, run_agent

            def available():
                return max(0., limit - (time.monotonic() - start))

            def save():
                state['seconds_used'] = round(min(MAX_ACTIVE_SECONDS, previous_use + max(0., time.monotonic()-start)),3)
                state['updated_unix'] = round(time.time(),3)
                self._write(state)

            def reserve_time(left):
                # If the process is killed during a callback, the checkpoint
                # conservatively charges its reserved time. A normal return
                # replaces that reservation with measured elapsed time.
                state['seconds_used'] = round(min(MAX_ACTIVE_SECONDS, previous_use +
                    max(0., time.monotonic()-start) + left), 3)
                state['updated_unix'] = round(time.time(),3)
                self._write(state)

            def read_evidence(kind):
                left = available()
                if left <= 0:
                    raise GoalError('Active session time limit reached.')
                reserve_time(left)
                try:
                    with _bounded_call(left):
                        return self._local(kind, scope, goal)
                finally:
                    save()

            state['status'] = 'running'; save()
            for step in state['steps']:
                if step['status'] == 'done': continue
                if done >= max_steps or available() <= .01:
                    break
                kind = step['kind']
                if kind == 'reason' and model is None:
                    outputs.append({'kind': 'reason', 'status': 'paused', 'message': 'Resume using the trusted local model; no model call started.'})
                    break
                if kind == 'reason' and state['model_calls'] + 2 > MAX_MODEL_CALLS:
                    state['status'] = 'budget_exhausted'; save(); break
                if step['attempts'] >= MAX_STEP_ATTEMPTS:
                    step['status'] = 'failed'; state['status'] = 'failed'; save(); break
                step['attempts'] += 1; step['status'] = 'running'; save()
                try:
                    result = None
                    if kind == 'outline':
                        result = {'message': 'Plan and owner-selected local scope established; no external actions authorized.'}
                    elif kind in LOCAL:
                        preview, version, digest = read_evidence(kind)
                        step.update({'digest': digest, 'version': version})
                        # If two project observations span different versions, stop; never mix stale evidence.
                        prior_versions = {s['version'] for s in state['steps'] if s is not step and s['status'] == 'done' and s['kind'] in ('inspect_project','read_file')}
                        if kind in ('inspect_project','read_file') and prior_versions and (version not in prior_versions):
                            raise GoalError('Private project changed between selected reads; submit a fresh goal.')
                        evidence[kind] = preview
                        result = {'observation_digest': digest, 'version': version, 'untrusted_data': True,
                                  'message': 'Authorized local evidence read; raw source not printed or checkpointed.'}
                    elif kind == 'reason':
                        # Prior-session observations are not retained. Re-read only exact owner scope
                        # and require equal evidence digests; a changed project requires a new plan.
                        for prior in state['steps']:
                            if prior['status'] != 'done' or prior['kind'] not in LOCAL or prior['kind'] in evidence:
                                continue
                            preview, version, digest = read_evidence(prior['kind'])
                            if digest != prior['digest'] or version != prior['version']:
                                raise GoalError('Local evidence changed after checkpoint; submit a fresh reviewed goal.')
                            evidence[prior['kind']] = preview
                        # Reserve the full fast-profile model call budget before invoking. Never
                        # grant tools or use outer SIGALRM; run_agent manages its own deadlines.
                        with self._lock('model', nonblocking=True):
                            left = available()
                            if left <= .01: raise GoalError('Active session time limit reached.')
                            state['model_calls'] += 2; reserve_time(left)
                            reasoning_goal = goal + '\nPlan or answer only; no external action. Explain selected private evidence without dumping raw source. Say what the owner must do separately.'
                            try:
                                result = run_agent(reasoning_goal, model, mode='fast', context=evidence or None,
                                                   tools=None, grants=(), budget_seconds=left)
                            finally:
                                save()
                        # Transient user-facing answer only. No model transcript stored.
                        answer = result.get('answer') if isinstance(result, dict) else None
                        if type(answer) is not str or not answer.strip():
                            raise GoalError('No validated reasoning answer was returned.')
                        from verification import verify_answer
                        checked=verify_answer(goal, {'answer':result.get('answer_content',answer),
                                                    'evidence_used':result.get('evidence_used',[]),
                                                    'uncertainties':result.get('uncertainties',[])},
                                              result.get('evidence',[]))
                        if checked['has_failures']:
                            result['status']='partial'
                            answer='Verification found a discrepancy; treat this result as provisional. '+answer
                        if SECRET_RE.search(answer):
                            answer = '[Potential credential omitted from reasoning output.]'
                        quality = 'complete' if result.get('status') == 'complete' else 'partial'
                        result = {'answer': answer[:MAX_TRANSIENT], 'reasoning_status': quality,
                                  'claims_not_actions': True,'independent_verification':checked}
                        if quality == 'partial':
                            step['status'] = 'pending' if step['attempts'] < MAX_STEP_ATTEMPTS else 'failed'
                            state['status'] = 'paused' if step['status'] == 'pending' else 'failed'
                            outputs.append({'kind': kind, 'status': 'partial', **result})
                            save(); break
                    elif kind == 'report':
                        result = {'message': 'Read-only plan completed. Reasoning output is transient; no physical or external action was performed.'}
                        state['status'] = 'complete'
                    elif kind == 'clarify':
                        result = {'message': 'Please specify the missing details or approved local scope. Submit a fresh clarified goal; this goal does not access external services.'}
                        state['status'] = 'needs_clarification'
                    elif kind == 'approval':
                        result = {'message': 'Owner review required. This runner cannot perform edits, sends, execution, purchases, or external actions. Use the separate explicit owner CLI only after reviewing the exact operation.'}
                        state['status'] = 'needs_owner_action'
                    else:
                        raise GoalError('Unsupported capability.')
                    if step['digest'] is None:
                        step['digest'] = _hash(result)
                    step['status'] = 'done'; done += 1
                    outputs.append({'kind': kind, 'status': 'done', **result})
                    save()
                    if state['status'] in STOP: break
                except KeyboardInterrupt:
                    step['status'] = 'pending' if step['attempts'] < MAX_STEP_ATTEMPTS else 'failed'
                    state['status'] = 'paused' if step['status'] == 'pending' else 'failed'; save(); break
                except Exception:
                    # Never persist exception text, private paths, source, model output or credentials.
                    step['status'] = 'failed'; state['status'] = 'failed'; save()
                    outputs.append({'kind': kind, 'status': 'failed', 'message': 'This bounded read/reason step failed or its authorized evidence changed. No action was performed; submit a fresh goal if needed.'})
                    break
            if state['status'] == 'running':
                state['status'] = 'budget_exhausted' if previous_use + (time.monotonic()-start) >= MAX_ACTIVE_SECONDS else 'paused'
                save()
        return {'task': self.describe(state), 'outputs': outputs}


def _scope_args(p):
    p.add_argument('--project')
    p.add_argument('--file')
    p.add_argument('--skills', action='store_true')
    p.add_argument('--local-model', action='store_true', help='Explicitly use the existing private local ARK model')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan'); p.add_argument('goal'); _scope_args(p); p.add_argument('--seconds', type=float, default=60)
    p = sub.add_parser('resume'); p.add_argument('task_id'); p.add_argument('goal'); _scope_args(p); p.add_argument('--steps', type=int, default=MAX_STEPS); p.add_argument('--seconds', type=float, default=MAX_SESSION_SECONDS)
    p = sub.add_parser('status'); p.add_argument('task_id')
    p = sub.add_parser('cancel'); p.add_argument('task_id')
    sub.add_parser('list')
    a = parser.parse_args()
    try:
        runner = GoalRunner()
        if a.command in ('plan', 'resume'):
            scope = GoalScope(project=a.project, file=a.file, skills=a.skills)
            model = None
            if a.local_model:
                from ark import agent_model
                model = agent_model
            if a.command == 'plan': result = runner.plan(a.goal, scope=scope, model=model, seconds=a.seconds)
            else: result = runner.resume(a.task_id, a.goal, scope=scope, model=model, max_steps=a.steps, seconds=a.seconds)
        elif a.command == 'status': result = runner.status(a.task_id)
        elif a.command == 'cancel': result = runner.cancel(a.task_id)
        else: result = runner.list_tasks()
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    except (GoalError, OSError, ValueError, RuntimeError, PermissionError) as exc:
        parser.exit(2, f'Goal runner unavailable: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
