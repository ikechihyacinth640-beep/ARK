# ARC Hive (ARK)

ARC Hive links three separate roles without replicating model weights or evading free quotas:

* **Firebase Spark**: static dashboard, Google identity, private Firestore task ledger and approved memory. No paid Functions, Cloud Run, billing account, external model API, or backend service account.
* **GitHub Codespaces**: the existing Nanbeige 4.3-3B CPU model; one task at a time, bounded role depth using ARK's planner, solver, critic and reviewer, with existing resource lease and independent verification. Stop the Codespace when done. Only a single explicitly selected owner task is accepted per command.
* **GitHub Actions**: CI checks for this repository and the existing Android build workflow; not a general-purpose server or an inference quota workaround. No private tasks or secrets on hosted runners.

## GitHub-only operation (current)

While Firebase account capacity is unavailable, use the same task state machine with an ignored private SQLite ledger inside the existing Codespace:

```sh
python3 hive_local.py queue '17*6' --kind arithmetic
python3 hive_local.py list
python3 hive_local.py show JOB_ID
python3 hive_local.py run JOB_ID --approve
python3 hive_local.py show JOB_ID
python3 hive_local.py note 'I prefer concise answers' --approve
python3 hive_local.py queue 'Explain this preference' --use-memory --mode balanced
```

The `run` command loads one managed model only for question tasks; exact calculations do not start the model. The task ledger survives normal Codespace stops and resumes (not deletion). CI is separate and receives only reviewed source; it does not receive private questions or notes. Run [ARC Hive regression checks](../../actions) for repository tests. Firebase remains optional and inactive until the owner can create a dedicated project.

## Deployment (free plan only)

1. Create a distinct Spark Firebase project (do not reuse the Keep Track project or enable billing). Register a web app and enable Hosting, Google sign-in and Cloud Firestore Standard in production/locked mode. Do NOT select test/public rules. Use the official Firebase CLI in an authorized browser or cloud session: `firebase deploy --project YOUR_PROJECT_ID --only hosting,firestore:rules`. The dashboard reads Firebase's reserved Hosting configuration endpoint. If the CLI asks to upgrade billing, stop instead.
2. Visit the deployed web.app page. Sign in; enqueue a question or arithmetic task. Choose the task's worker command in the ledger. The code only accepts an exact job ID, not arbitrary shell or external tool requests.
3. Open the existing private Codespace and check out the project update. Run the command displayed by the dashboard. Paste the short-lived Firebase ID token into the hidden prompt, not a shell argument, public issue, GitHub secret, or chat. Clear the clipboard afterwards. The ID token is used only against the fixed Firestore API and never stored. An active Firebase session is needed for a fresh token. Each worker processes a single job, then exits; model inference uses the managed resource session. No automatic Codespace wake or keepalive.
4. Refresh the dashboard to see the durable result. If a worker was interrupted, the job remains running until its lease expires (19 minutes); cancel it and explicitly submit a replacement. We do not auto-repeat jobs after an uncertain result. A worker compares document revisions on every mutation to prevent duplicate claim/completion.
5. Notes are saved only by the user in their own private memory collection. Selected matching notes are bounded and supplied as untrusted evidence on explicit opt-in; there is no automatic self-retraining or self-modification.

## Validation

`python3 -m unittest discover -q`; `node --check hive_web/app.mjs`. Test actual auth, cross-user rule isolation, create/claim/complete, persistence after stopping the worker, and live model locally before calling the deployment complete. Unit tests alone do not establish a live Firebase integration. Free Spark limits and Codespaces included usage apply; no claim of unlimited compute, benchmark-leading performance, or error-free operation.

## Open-source foundations

Existing ARK modules integrate pinned llama.cpp, role orchestration, MCP, deterministic verification, reviewed learning, skills and workspace scheduling. Hive uses Firebase's modular SDK and its standard REST API. Keep high-cost optional pieces out of this small CPU worker until benchmark evidence justifies them. [LangGraph](https://github.com/langchain-ai/langgraph), [Aider](https://github.com/Aider-AI/aider), [EvalPlus](https://github.com/evalplus/evalplus), [DSPy](https://github.com/stanfordnlp/dspy), [Outlines](https://github.com/dottxt-ai/outlines), and [A2A](https://github.com/a2aproject/A2A) are reviewed reference projects for bounded orchestration, code indexing and future evaluation. Their presence in this document does not mean installed or connected. Respect licenses and pin audited dependencies before importing any implementation.

### Independent CI evidence readback

After a repository CI or Android workflow completes, inspect its exact run ID and full commit SHA, then save its verified success to the private Codespace:

```sh
python3 hive_ci.py RUN_ID --commit FULL_40_CHARACTER_SHA --workflow hive --record
```

The receipt checks the public repository, selected workflow, branch, exact commit, event and observed conclusion. Only a successful completed run can be recorded as evidence; pending or failed runs remain distinct. Add `--workflow android` for the existing fixed demo workflow. This provides a deliberate, bounded return channel from the CI body into the Codespaces body without exposing personal data to public runners.

### Grounding factual questions (GitHub-only)

An ordinary model answer is not a verified fact. Select a public reference URL yourself and use `python3 hive_local.py queue 'What is the main finding?' --kind reference --source https://example.org/page` then run that ID. The worker uses the existing bounded HTTP text reader, selects relevant excerpts, feeds only those to the model and shows the actual source. For a short model answer, it checks that the literal phrase occurs in the top relevant excerpt; otherwise it withholds the generated answer and returns the evidence. This is a conservative support check, not blanket factual verification, and it never sends private memory to the web. The Firebase dashboard currently supports question and arithmetic tasks only.

### Recursive, evaluation-gated policy improvement

`python3 hive_improve.py cycle --rounds 2 --approve` runs up to two reviewed policy transitions: from ordinary generation to exact arithmetic routing, then to exact literal output routing. The separate training and holdout cases check exact correctness, safe abstention and no false exact responses. Only a strictly improving candidate with no false-exact routes becomes active. A new version uses the previous accepted policy as its baseline, stops at convergence, and can be rolled back with `python3 hive_improve.py rollback VERSION --approve`. This is bounded adaptation of reasoning orchestration, not model training, consciousness or unrestricted code modification. The private profile history stays in the Codespace. General model tasks still require their own factual evaluation. `python3 hive_improve.py identity` returns the actual relationship between ARK, ARC Hive, the founder and ChatGPT/Codex.

### Research-backed foundation

See [BLUEPRINT.md](BLUEPRINT.md) for the model architecture research, conditional
owner-note retrieval and the bounded native-thinking comparison. The comparison
is explicit and does not automatically modify the model, permissions or policy.

### Independent routing audit and virtual indicator

`python hive_improve_audit.py` performs a separate synthetic audit of the
existing reviewed policies. It reports accuracy, false exact routes and median
routing time, recommending only genuinely better reviewed configurations.
The audit does not change the current policy. The approved, bounded
`hive_improve.py` cycle and rollback remain separate. These evaluations are
not a benchmark of the model's general intelligence.

`python hive_device_demo.py --brightness 35 --approve` demonstrates preview,
explicit approval, verification and a latched stop on an in-memory virtual
indicator. It does not interface with any attached device, real hardware,
driver, device bus, network, or the model's tool registry. Real integration
requires a separately reviewed, specific device, its official interface,
owner authorization and device-specific testing.

### Cloud workspace inventory

`hive_cloud_inventory.py` is a read-only, account-scoped inventory importer.
It accepts an owner-supplied JSON export from the official [GitHub Codespaces
account endpoint](https://docs.github.com/en/rest/codespaces/codespaces#list-codespaces-for-the-authenticated-user)
and displays owned workspace names, state and machine capacity. Unknown or
unowned records are excluded; raw credentials and URLs are not displayed.
Use existing authorized access. An owner can export the list via GitHub's
official CLI and pipe it to the importer:

```sh
gh api --method GET '/user/codespaces?per_page=100' | python hive_cloud_inventory.py --owner YOUR_GITHUB_LOGIN
```

The import does not verify ownership independently of the trusted export, and
the result is only a point-in-time inventory. It never accesses unknown hosts,
starts another machine, claims abandoned machines, executes remote commands,
provisions resources or registers a new model tool. No new provider account
or payment is required for this module.
