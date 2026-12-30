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
