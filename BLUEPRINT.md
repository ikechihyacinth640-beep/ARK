# ARC Hive: research-backed small-model blueprint

The objective is to improve the existing CPU model on the same single, private
GitHub Codespace without new billing, unattended workers, extra cloud accounts,
or a second simultaneous model. GitHub Actions checks code; it is not an
inference service. Firebase remains deferred.

## Foundation reviewed

| Foundation | Research finding | ARC Hive decision |
| --- | --- | --- |
| [Nanbeige4.3-3B](https://huggingface.co/Nanbeige/Nanbeige4.3-3B) | Looped transformer, teacher distillation, staged reasoning/tool training; native thinking is supported by the model template. | Keep the installed model; compare native thinking with ordinary mode using the same questions and output caps. |
| [GLM-5.4](https://huggingface.co/zai-org/GLM-5.4) | Looped transformer and large-scale coding training. | Retain bounded sequential role passes; no claim that role prompting changes model architecture. |
| [DeepSeek-V4.1-Flash](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash) | Sparse computation and conditional Engram memory. | Application-level conditional lookup of owner-saved notes using FTS5 BM25, without loading another neural model. |
| [Kimi K3.1 Pro](https://huggingface.co/moonshotai/Kimi-K3.1-Pro) | Expert routing and long-context architecture at extremely large scale. | Keep existing bounded role router and explicit job ledger; retrieve only relevant context rather than simulating trillion-parameter weights. |
| [Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B), [Qwen3.5-4B GGUF](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) | Hybrid attention; smaller model is a possible challenger. | Sequential comparison only after checking available storage, RAM, license and runtime compatibility. |
| [SmolLM3](https://huggingface.co/blog/smollm3) | Documented curated data and training curriculum. | Separate development examples from held-out evaluation; don't train on the evaluation set. |
| [MiniCPM5-2B](https://huggingface.co/openbmb/MiniCPM5-2B), [LFM3-1.7B](https://huggingface.co/blog/liquidai/lfm3) | Smaller-model and efficient edge architectures. | Further candidates only; not installed or benchmarked in this release. |
| [Test-time compute research](https://arxiv.org/abs/2408.03314), [DSPy GEPA](https://github.com/stanfordnlp/dspy/blob/main/docs/docs/getting-started/gepa-optimization.md) | Allocate effort to task difficulty and evaluate revisions independently. | Existing finite routing evaluation stays separate from model accuracy; add a bounded native-thinking comparison. No unattended policy activation or model-authored code changes. |

These models differ fundamentally in hardware requirements, licenses and
training methods. The linked reports describe their developers' results, not
our independent benchmark. We have not recreated their neural architecture,
trained new weights, or achieved frontier-model performance.

## Implemented in this release

* **Conditional memory:** SQLite FTS5 indexes all existing owner-approved notes
  and maintains insert/delete/update triggers in the same transaction. BM25
  ranking selects up to three relevant notes, with stopword filtering and
  parameterized queries. Notes are retrieved only when explicitly requested.
  Older notes no longer vanish from retrieval merely because 100 newer notes
  exist. Where FTS5 is unavailable, the bounded 100-note scan still works.
  Forget removes the active note and its index entry; it is not a forensic
  secure-erase guarantee. Notes, prompts and index files stay in ignored local
  private storage.
* **Native thinking comparison:** `python hive_blueprint.py --count 1 --approve`
  runs one ordinary and one native-thinking call through the same installed
  model and bounded session. `--count 4` selects four original public cases
  across logic, arithmetic, code and data, with per-call token and deadline caps.
  Output records scores, timing and availability only. The ordinary model
  temperature and thinking temperature follow the existing runtime defaults.
  No hidden reasoning or raw model text is persisted. A missing final answer
  counts as a failure. This is a small smoke test, not an intelligence ranking.
* Existing arithmetic, evidence checks, approved tool boundary, and finite
  routing policy remain unchanged. Production native thinking is not enabled
  automatically; a score improvement on a few cases alone would not establish
  that it is more accurate or efficient across tasks.

## Next validation gates

Measure several disjoint task sets, peak RSS, duration and complete final-answer
rate before changing production inference settings. Compare currently installed
Q4 with Q6 or another model sequentially only if verified available resources
and quota permit. Check the pinned runtime's KV cache options before choosing a
new setting. Never claim 512K practical context or MoE from software routing.
Every experiment is owner-run, time-bounded, reversible and preserves existing
permissions and the single-model lease.
