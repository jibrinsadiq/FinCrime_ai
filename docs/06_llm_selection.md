# 06. LLM Selection

**Status (Day 1):** provider-agnostic. The code uses an `LLMClient` interface selected by `LLM_PROVIDER` (`azure_openai` | `anthropic` | `ollama` | `mock`). Azure OpenAI is preferred if a subscription is available. The provider will be confirmed before Day 3, once available API keys are known. Check current model versions and prices at build time.

## 6.1 Criteria
| Criterion | Why it matters here |
|---|---|
| Reasoning & tool-calling reliability | Supervisor routing and multi-step investigations |
| Structured output (JSON schema) | Every agent output is validated |
| Long context | Transaction histories, policies, case files |
| Faithfulness / low hallucination | Narratives go to regulators |
| Data residency & enterprise terms | Customer financial data; must stay in an approved tenant/region, no training on data |
| Azure fit | Target stack is Azure (Entra, Key Vault, private endpoints) |
| Latency & cost | Thousands of cases per month |
| Local/offline option | Development without cloud keys |

## 6.2 Options
| Option | Pros | Cons |
|---|---|---|
| Azure OpenAI (GPT family) | Native Azure: Entra auth, managed identity, private endpoints, regional deployment | Requires Azure subscription and quota |
| Claude via Azure AI Foundry, AWS Bedrock or Anthropic API | Strong reasoning, tool use and long-context faithfulness | Check availability in the target Azure region/tenant |
| Open-weight via Ollama (local) | Free, offline, data never leaves the laptop | Weaker tool calling; slower on CPU |

## 6.3 Recommended tiering (model routing by task)
| Task | Tier |
|---|---|
| Supervisor routing, compliance reasoning | Strong reasoning model |
| Specialist agents (tool use, extraction) | Mid-tier model |
| Narrative drafting | Strong model (quality + faithfulness) |
| Classification, PII checks, simple summaries | Small/cheap model |
| LLM-as-judge in evaluation | A different model family from the generator where possible, to reduce self-preference bias |
| Embeddings | Embedding model (open decision with vector DB) |

## 6.4 Implementation notes
- Provider-agnostic wrapper (LangChain chat model interface) so the model is a config value, not code.
- Temperature 0 for routing/extraction; low (≤0.3) for narratives.
- Model name + version logged in every audit record and trace.
- Fallback chain configured per tier (see `03_agent_architecture.md` §3.4).
- Local dev: allow a mock LLM for deterministic unit tests, and Ollama or an API key for integration runs.
