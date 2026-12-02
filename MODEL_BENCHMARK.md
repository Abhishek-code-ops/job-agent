# Local model benchmark

Status: complete. Both Qwen3 4B Q4 (2.5 GB) and Qwen3 8B Q4 (5.2 GB) are installed; both are Apache-2.0. This compares two sizes of one model family, so it measures size/latency trade-offs rather than differences across model families.

License and size references: [Qwen3 4B model card](https://huggingface.co/Qwen/Qwen3-4B), [Qwen3 8B model card](https://huggingface.co/Qwen/Qwen3-8B), [Ollama Qwen3 tags](https://ollama.com/library/qwen3/tags).

Benchmark uses one fixed, fictional prompt per task and model: JSON-constrained fact extraction and job scoring, plus concise outreach writing. It uses temperature 0.6, presence penalty 1.5, Ollama's separate thinking channel, and a 4,096-token cap. The client stores only final `content`, not the separate reasoning field. Raw final outputs and timings are in ignored `data/model_benchmark.json`. No personal resume, inbox or contact data is sent in this benchmark.

| Model | Parse | Score | Email | Observation |
|---|---:|---:|---:|---|
| Qwen3 4B Q4 | 30.3 s | 17.4 s | 3.6 s | Returned structured outputs, but the score missed FastAPI as API evidence and the email was too terse. |
| Qwen3 8B Q4 | 4.9 s | 5.1 s | 3.2 s | Returned accurate structured facts and a more useful score; outreach was readable but made an unsupported fit claim. |

Selection: use `qwen3:8b-q4_K_M` as the initial local model. It was faster and more complete in this small run. Keep every generated response as a draft and run a fact/evidence check before use. The email fit claim shows why that check is required. This is only one short prompt per task; repeat with real, user-approved validation examples before treating the choice as final.

The locally installed `nemotron-3.5-lightning:latest` is 25 GB (32.9B Q4_K_M); it does not fit the 12 GB VRAM budget and was excluded. Qwen3 4B and 8B ran 100% on GPU with Ollama reporting a 4,096 context. The instruction to include Nemotron when locally present conflicts with the 12 GB-fit restriction; it is documented but not benchmarked.

Gemma 3 was removed after its custom terms were found not to meet the strict OSS requirement; it was not benchmarked or used.

The locally installed `nemotron-3.5-lightning:latest` is 25 GB (32.9B Q4_K_M); it does not fit the 12 GB VRAM budget. Do not load it as a production candidate. Record it as excluded unless the user changes the hardware budget. Gemma 3 was rejected for this benchmark because its custom terms do not meet the user's open-source-only requirement; its partial download was interrupted before use.
