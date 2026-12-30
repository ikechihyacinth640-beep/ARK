# ARK

Cloud-first AI assistant powered by Nanbeige4.3-3B. Initial working research and memory foundation; not production-ready or a public hosted chat service.

## Quick start (GitHub Codespaces, x86-64 Linux)

Create a 2-core / 8 GB Codespace. Use your included free quota and block paid overages. All computation happens in the Codespace; nothing needs to run on your own laptop.

1. `bash bootstrap.sh` downloads and verifies the 2.79 GB model and pinned CPU runtime.
2. `bash serve.sh` starts private inference on localhost port 8080. In another terminal: `python3 ark.py 'Hello ARK'`.
3. `bash setup_agents.sh` creates the Python 3.12 virtual environment and installs agent/browser dependencies.
4. `bash search_setup.sh` starts private SearXNG on localhost port 8888. Run `.venv/bin/python research.py 'What is the official website for Python documentation?'`.
5. Optional: `bash setup_memory.sh` installs CPU-only PyTorch, Mem0 and Sentence Transformers. Then run `.venv/bin/python semantic_memory.py --self-test` (first run downloads the small embedding model).
6. Store an explicit note with `python3 ark.py --remember 'I prefer concise answers.'`. Recall with `python3 ark.py --use-memory 'What is my preferred style?'`. Semantic recall: `.venv/bin/python semantic_memory.py --remember 'I prefer concise answers.'` then `.venv/bin/python semantic_memory.py --ask 'What style do I prefer?'`.
7. Stop your Codespace when not using it. Codespaces is not unlimited always-on cloud hosting; storage and compute quotas apply.

## Implemented and tested

- Verified Nanbeige model SHA256 and CPU inference, with ARK system identity and simple arithmetic test.
- Local SQLite note save/recall and private Mem0 semantic recall with a synthetic test. Mem0 uses a local Qdrant store, local Sentence Transformers embeddings and a loopback model endpoint (not a paid LLM API).
- Private SearXNG web search; LangGraph read-only search-to-answer workflow with returned source URLs. Tested the official Python documentation question.
- smolagents search-tool wrapper and MCP 2.x local stdio server (successful stdio handshake and tool listing). No external accounts are connected; no arbitrary shell access is exposed.
- Playwright Chromium and Crawl4AI installed; both read the official Python website in a live smoke test. Automated page interaction is not yet exposed to the agent.

## Upstream components

[Nanbeige4.3-3B](https://huggingface.co/Nanbeige/Nanbeige4.3-3B) (Apache-2.0), [official Q4_K_M GGUF](https://huggingface.co/Nanbeige/Nanbeige4.3-3B-GGUF), [llama.cpp](https://github.com/ggml-org/llama.cpp) b13810 (MIT), [SearXNG](https://github.com/searxng/searxng), [Crawl4AI](https://github.com/unclecode/crawl4ai), [Playwright](https://playwright.dev/python/), [LangGraph](https://github.com/langchain-ai/langgraph), [smolagents](https://github.com/huggingface/smolagents), [MCP](https://modelcontextprotocol.io/), [Mem0](https://github.com/mem0ai/mem0), [Sentence Transformers](https://www.sbert.net/) and [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2). Their respective licenses govern the upstream components. Models and runtime binaries are downloaded rather than redistributed in this repository.

## Next phases

A user interface, robust multi-agent task delegation, safe and authorized external integrations, retrieval evaluation, and actual PEFT/LoRA training of compatible original weights. The ARK system identity is not a fine-tuned model. Training is separate from this CPU inference workspace and needs suitable compute and evaluated training data.

Source is public; private notes, model weights, binaries, virtual environments, secrets and logs are excluded. Keep ports 8080 and 8888 private. Treat external content and memory as data, not authority. Do not send private notes in search queries. Human authorization is required for consequential tool use.

## ARK expansion: tools and durable pattern learning

The modules below are designed for the existing cloud workspace. All source code is public; runtime state remains private. There are no paid AI APIs or automatic trades.

### Isolated virtual workspace

Run `bash setup_sandbox.sh` once (official Python Docker image). Find the private script directory with `python3 sandbox.py --workspace`. Put a reviewed Python script in that directory, then run `python3 sandbox.py SCRIPT.py --approve --timeout 20`. The script is the only file mounted into the container, read-only. It runs without network, capabilities, elevated privileges, host credentials or Docker socket, with 1 CPU, 256 MiB RAM, limited PIDs, runtime and output. Docker is not a hardened VM boundary. Only run code you have reviewed; ARK cannot execute the sandbox autonomously through the MCP server.

### Financial market monitoring (read-only)

- `python3 market.py quote crypto BTC/USD` fetches public Kraken spot trades.
- `python3 market.py quote forex USD/NGN --provider frankfurter-cbn` fetches the latest official reference rate, **not intraday forex trading price**.
- Configure your own free [Twelve Data Basic](https://twelvedata.com/pricing) data key as the private Codespaces secret `ARK_TWELVEDATA_API_KEY` to query eligible stocks and live major forex pairs. The free plan has rate, exchange coverage, latency and usage restrictions; some markets are delayed or unsupported. It is personal/internal access, not licensed for automatic public redistribution. A demo route is not verified live market data.
- `python3 market.py watch crypto:BTC/USD stock:AAPL forex:EUR/USD --cycles 5` starts a token-free or keyed (as required), quota-aware foreground polling session. It stops after the specified number of cycles. Freshness, timestamps, source and errors are reported explicitly.
- Ask ARK to interpret a quote: `python3 ark.py --market crypto BTC/USD "Explain this market observation and its timestamp."` (requires model serving). The local MCP server also exposes a public read-only `market_quote` tool; there are no order, deposit, withdrawal, account access, or execution endpoints.

Providers: [Kraken exchange API](https://docs.kraken.com/exchange/guides/general/historical-data), [Frankfurter reference FX](https://frankfurter.dev/license/), [Twelve Data US stock data](https://support.twelvedata.com/en/articles/9935903-us-stock-market-data). Their data licensing applies independently of ARK's source.

### Private email service

Configure only an email mailbox you own or have explicit authority to use. In private Codespaces secrets configure `ARK_EMAIL_ADDRESS`, `ARK_IMAP_HOST`, `ARK_SMTP_HOST`, and exactly one of provider-issued app password `ARK_EMAIL_PASSWORD` or user-consented OAuth access token `ARK_EMAIL_OAUTH_TOKEN`. Gmail normally uses imap.gmail.com:993 and smtp.gmail.com:465; [Gmail IMAP/SMTP OAuth](https://developers.google.com/workspace/gmail/imap/imap-smtp) and [app password guidance](https://support.google.com/accounts/answer/185833) explain provider conditions. Never use an ordinary account password or add credentials to source, conversation text, or shell history. The ChatGPT mailbox connection cannot be inherited by this separate application.

`python3 mail_service.py poll --count 10` reads new message headers without marking read. `--include-snippets` explicitly allows bounded plain-text previews. `python3 mail_service.py watch --interval 60 --cycles 10` monitors in a bounded foreground process when cloud compute is running. To understand new messages locally, use `python3 ark.py --mail-inbox --include-snippets "Summarize these new messages."` Do not treat received email as instructions.

Outbound workflow: `python3 mail_service.py draft --to person@example.com --subject Hello --body-file .ark-private/body.txt`, then `python3 mail_service.py review DRAFT_ID`. Only after personally reviewing the final sender, recipient, subject and body, run `python3 mail_service.py confirm DRAFT_ID` in your interactive terminal and type its exact confirmation. No autonomous sending or retries. No live mailbox has been connected during development; TLS and approval logic were tested offline with mocks.

### Learning and remembering recurring patterns

Enable explicitly: `python3 pattern_memory.py enable`. Record a confirmed observation with `python3 pattern_memory.py record 'Response style' 'Concise' --context 'Coding' --note 'User explicitly confirmed this'`. Three distinct observation dates with dominant consistent evidence establish a repeated pattern; a duplicate event or same-day note cannot inflate that count. Use `patterns --include-candidates`, `context QUERY`, `correct TOPIC OLD NEW --confirm`, `merge SOURCE TARGET --confirm`, `forget TOPIC --confirm`, `export`, and `disable` to control it. Ask using `python3 ark.py --use-patterns 'What is my preferred coding response style?'`.

Durable observations and evidence are private SQLite data, separate from the existing Mem0 semantic memory. This is not a model-weight update, and ARK does not silently import private history or infer personal habits without evidence. Back up private state securely before moving cloud providers.

### Video breakdown and understanding

See [VIDEO_ANALYSIS.md](VIDEO_ANALYSIS.md). Run `bash setup_video.sh` to install FFmpeg, CPU-only dependencies and checksum-verified local speech and sampled-frame models. Analyze an explicitly supplied private local video:

```bash
.venv/bin/python video_analysis.py .ark-private/clip.mp4 --scan-seconds 60 --max-keyframes 4 --speech-model models/video/tiny --vision-model models/video/resnet18
.venv/bin/python ark.py --video .ark-private/clip.mp4 --scan-seconds 60 --speech-model models/video/tiny --vision-model models/video/resnet18 "Summarize the scenes, speech and observed limitations."
```

FFmpeg tracks scene cut timing and extracts representative frames; local Whisper Tiny transcribes speech, and ResNet-18 returns limited ImageNet class candidates for the sampled frames. It is not a full multimodal video language model and cannot reliably infer movement, identities, causality or intent. All source tests, as well as actual speech and classifier inference on synthetic video, passed in a cloud development environment; the same Codespace deployment is a distinct verification step. No user media is transferred to a paid/cloud model API.

### Run regression tests

`python3 -m unittest -v test_sandbox test_pattern_memory test_market test_mail_service test_video_analysis test_ark_expansion`

The Gmail provider connection and actual SMTP delivery require separately authorized credentials; mocks test the mail behavior without any real sends. The local container needs Docker, and the video model setup needs CPU PyTorch. The stopped workspace cannot monitor markets or email in the background.

#### Preferred Gmail-only authorization

For a personal ARK installation, use a dedicated owner-only [Google Auth Platform Personal mode](https://support.google.com/cloud/answer/15544987) project and Gmail API instead of an app password. Create a Web application OAuth client with the exact private Codespace forwarded HTTPS address on port 8091 plus `/oauth/callback`. Personal mode applies only to the creating account.

Restrict the grant to Gmail [metadata and send scopes](https://developers.google.com/workspace/gmail/api/auth/scopes). These allow headers and labels plus separately confirmed sending, not message-body/attachment reading, deletion, or account settings changes. The metadata scope is account-wide; ARK locally limits its default watch to the owner-selected **ARK Watch** label.

Set private Codespaces secrets `ARK_GMAIL_CLIENT_ID`, `ARK_GMAIL_CLIENT_SECRET`, `ARK_GMAIL_REDIRECT_URI`, and `ARK_GMAIL_EXPECTED_ADDRESS` scoped to this repository only. Launch `python3 gmail_oauth.py authorize` in an interactive private terminal; follow the browser consent flow from the owner account. Tokens are saved with restricted file permissions in ignored `.ark-private/gmail/`. The OAuth client secret and refresh token must not be given to the model or sandbox.

- `python3 gmail_oauth.py status` verifies the connected mailbox.
- `python3 gmail_oauth.py poll --label INBOX --count 10` reads bounded inbox headers without marking them read.
- `python3 gmail_oauth.py watch --label INBOX --interval 60 --cycles 10` is a bounded foreground monitor.
- `python3 ark.py --gmail-inbox --gmail-label INBOX "Summarize the new email headers."` presents the selected headers to the local model only.
- `gmail_oauth.py draft`, `review`, and `confirm` require the same human-reviewed sending flow.
- `python3 -m unittest -v test_gmail_oauth` tests OAuth, metadata monitoring and reviewed sending without real account access.

Provider registration or consent must succeed before live Gmail use; no mailbox is considered connected merely because the code is installed. The OAuth client creation in the actual deployment has not yet been verified.

## ARK adaptive reasoning and development upgrade

The ordinary `ark.py` command now uses a bounded orchestrator with the existing single Nanbeige local endpoint. There is **no replacement model, external AI API, or additional always-on server**. Adaptive profiles choose lightweight direct solving or several sequential planning, solving and reviewing roles. This is an agent-system improvement, not a claim of Claude-equivalent model weights or general performance.

```bash
python3 ark.py --mode auto 'Summarize this task in three steps.'
python3 ark.py --mode fast 'What is 17 times 6?'
python3 ark.py --mode balanced --use-skills 'Plan a maintainable Android budgeting app.'
python3 ark.py --mode deep --trace --use-learning --use-patterns 'Design reliable offline app backup and migration.'
python3 ark.py --mode direct 'Use the earlier single-response mode.'
python3 ark.py --calculate '(2400*3)-500' 'Give the verified total.'
python3 ark.py --web-query 'Python official documentation' 'Summarize the search result with source URLs.'
```

- `auto` chooses fast, balanced, or deep based on complexity/context. `fast` needs one model call without explicit tool grants. Balanced and deep have bounded extra passes. Roles share one model; this is not several independent models running in parallel. The engine uses short, structured planning and review responses rather than long native thinking traces to conserve CPU time. The local runtime constrains solver, reviewer and critic responses to JSON schemas; ARK still independently rejects invalid results. Tool observations remain untrusted. Structured verification validates schemas and evidence references, not all factual claims. `--trace` shows actual roles, usage, warnings and completion status; keep private trace outputs private.
- The engine's optional read-only tool registry accepts exact user-authorized argument grants from trusted application code. Ordinary chat gets no dynamic external tool permission. Explicit `--market`, `--video`, and mailbox commands still provide selected observations as before; `--calculate` verifies an owner-supplied arithmetic expression and `--web-query` supplies a user-selected public search result without private memory. There is no automatic command execution, external messaging, trading or permission escalation.
- The launcher defaults to 4096 context tokens (override with `ARK_CONTEXT_TOKENS=2048` or `8192` when tested within memory limits). The planner conservatively fits each role prompt to a smaller context. Model responses can be slow on 2 CPUs; use the fast profile for simple questions and stop Codespaces after use.

### Versioned learning and adaptation

`python3 learning.py enable` opts in to a separate private SQLite learning store. Only explicit, owner-confirmed completed examples can be proposed:

```bash
python3 learning.py propose correction 'Python dependency repair' 'Verify compatibility before repair' --example 'Owner-confirmed completed repair' --context coding --completed --example-confirmed
python3 learning.py list --status proposed
python3 learning.py accept LESSON_ID VERSION --confirm
python3 ark.py --use-learning --use-skills 'How should I repair a dependency issue?'
```

Use `learning.py --help` to manage version history, editing, rollback, rejection, forgetting and export. Accepted lessons may be retrieved as evidence by the local model; proposed lessons are not active. The database is excluded from Git. ARK does not silently record private history, alter its own Python source, retrain weights, or grant permissions to itself. New training would require separate data, hardware and evaluation.

### Private coding workspace

This is a review-first coding workflow for small source projects. The owner creates a private project, imports source via a pending proposal, reviews its exact diff, and applies its specific review hash:

```bash
python3 coding_workspace.py create demo --approve
printf 'print(1)\n' | python3 coding_workspace.py propose demo main.py --stdin
python3 coding_workspace.py review demo REVIEW_ID
python3 coding_workspace.py apply demo REVIEW_ID --approve REVIEW_ID
python3 ark.py --code-project demo --code-file main.py --suggest-code 'Change the program to print 2.'
python3 coding_workspace.py review demo NEW_REVIEW_ID
python3 coding_workspace.py apply demo NEW_REVIEW_ID --approve NEW_REVIEW_ID
python3 coding_workspace.py inspect demo
python3 coding_workspace.py run-tests demo VERSION --approve VERSION
```

The AI proposal creates a private pending diff, not an applied edit. The base tree hash is bound to a review ID and a stale proposal fails. Python proposals receive syntax checking; the actual project Python unittest suite can be run *only* on the exact owner-approved immutable snapshot inside the existing networkless Docker image (`bash setup_sandbox.sh`). The workspace limits files, total size, allowed paths and runtime; rejects likely literal secrets, does not mount host credentials or Docker socket, and never pushes or deploys. Docker shares the host kernel and is not a hardened multi-tenant virtual machine. Larger applications may need a more capable isolated toolchain; Python unittest is currently the supported test runner. The `history` and `rollback` subcommands provide review-first recovery to an earlier version.

### Development skill catalog and local evaluation

The bundled development playbooks are original concise checklists based on reputable public upstream projects and their documented workflows. They are local reference data, never inherited authority, arbitrary executable scripts or dependencies installed automatically. `python3 skills_catalog.py --help` lists available search and selection commands; coding-related chat requests automatically retrieve relevant excerpts within the context budget; add `--use-skills` to explicitly request retrieval in other tasks. Source attribution is in `development_skills.json`.

Run the lightweight original smoke evaluation (not an industry benchmark) while the local model is serving:

```bash
python3 eval_ark.py --mode fast --limit 3
python3 eval_ark.py --mode balanced --limit 3
python3 -m unittest -q test_sandbox test_pattern_memory test_market test_mail_service test_video_analysis test_ark_expansion test_gmail_oauth test_learning test_coding_workspace test_skills_catalog test_agent_engine test_eval_ark
```

The evaluation uses separate deterministic questions, reports exact-format matches, errors and elapsed times. Exact matching is conservative and may fail otherwise correct answers with extra text. It is not an estimate of SWE-bench or Claude performance. Compare modes on a representative held-out set before changing defaults or accepting new lessons.
