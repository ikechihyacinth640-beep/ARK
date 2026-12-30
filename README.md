# ARK

Cloud-first AI assistant. Early development; not a hosted public chat service.

## Quick start (GitHub Codespaces, x86-64 Linux)

1. Open this public repository in a Codespace on a 2-core / 8 GB machine. Confirm your included quota and set the overage budget to zero.
2. Run `bash bootstrap.sh` to download and verify the 2.79 GB model and pinned CPU runtime.
3. Run `bash serve.sh` in one terminal. Leave port 8080 private.
4. In another terminal, run `python3 ark.py 'Hello ARK'`.
5. Optional: `python3 ark.py --remember 'My preferred writing style is concise.'`, then `python3 ark.py --use-memory 'What style do I prefer?'`.
6. Stop the Codespace when not using it. This is CPU inference, not unlimited always-on hosting. No paid API is required by this implementation.

## Architecture and status

- Base model: [Nanbeige4.3-3B](https://huggingface.co/Nanbeige/Nanbeige4.3-3B), Apache-2.0; [official Q4_K_M GGUF](https://huggingface.co/Nanbeige/Nanbeige4.3-3B-GGUF).
- Inference: [llama.cpp](https://github.com/ggml-org/llama.cpp) b13810, MIT. ARK is a system identity, not newly trained model weights.
- Private SQLite memory: explicit save and recall, excluded from source control.
- Planned: SearXNG, Crawl4AI, Playwright, LangGraph, smolagents, MCP, Mem0, Sentence Transformers, and evaluated fine-tuning. These are not yet shipped or certified as working. Tool integrations must be allowlisted and require appropriate authorization; web content and tool outputs are untrusted.

The repository contains source and setup scripts only, not downloaded weights, runtimes, credentials, private memories or logs. Never make the inference port public without authentication and rate limits.
