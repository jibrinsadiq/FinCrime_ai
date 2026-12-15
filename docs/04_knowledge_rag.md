# 04. Knowledge Access: Hybrid RAG (Vector + GraphRAG)

## 4.1 Knowledge sources
| Source | Content | Used by |
|---|---|---|
| Regulations & guidance | FATF typologies and recommendations, public AML guidance, SAR guidance | Compliance & Reporting agent |
| Internal policy (synthetic) | AML policy, thresholds, escalation procedures, risk appetite | Compliance & Reporting, Supervisor |
| Case history (synthetic) | Past investigations and outcomes | Compliance & Reporting |
| Adverse media (synthetic) | News-style articles about entities | KYC & Screening agent |
| Entity graph | Customers, accounts, counterparties, companies, directors, addresses, devices | Transaction & Network Investigator (GraphRAG) |

## 4.2 Vector RAG pipeline
1. **Ingest:** PDF/HTML/Markdown → text; keep source, section, page, effective date, version.
2. **Chunk:** structure-aware (by heading/section), ~500–800 tokens, 10–15% overlap.
3. **Metadata:** `doc_id`, `title`, `section`, `page`, `jurisdiction`, `effective_date`, `classification`, `allowed_roles`, `allowed_groups` (ACL).
4. **Embed:** same provider as the LLM; local `bge-small` fallback (D3).
5. **Store:** Qdrant locally, Azure AI Search in cloud (D2).
6. **Retrieve:** hybrid = BM25 keyword + dense vector, fused with Reciprocal Rank Fusion, then cross-encoder reranker, top-K (K=5–8).
7. **Filter:** ACL filter applied **inside** the retrieval query (pre-filter), never after generation.
8. **Generate:** the agent answers only from retrieved chunks; each claim cites `[doc_id §section p.X]`.

## 4.3 GraphRAG
- Build an entity graph from structured data (NetworkX locally; Neo4j optional).
- Node types: Customer, Account, Counterparty, Company, Person (director/UBO), Address, Device, Document.
- Edge types: `OWNS`, `TRANSFERS_TO` (with amount/date), `DIRECTOR_OF`, `SHARES_ADDRESS`, `MENTIONED_IN`.
- Graph queries: k-hop neighbourhood, paths to sanctioned/PEP nodes, cycles, community detection.
- Graph context is serialised into compact text (or summaries per community) and combined with vector results.
- **Hybrid query flow:** question → entity linking → graph neighbourhood + vector search → merge and rerank → answer with citations to both documents and graph paths.

## 4.4 Citation rules
- Every factual sentence in a narrative must cite a chunk ID, transaction ID, KYC record or graph path.
- The validator checks that each citation exists, the user is allowed to see it, and the cited text supports the claim (LLM-judge or string overlap check).
- Claims without valid citations are removed or flagged before the human sees the draft.

## 4.5 Freshness and versioning
- Documents carry `effective_date` and `version`; superseded versions are excluded by default.
- Re-index job on document change; index version recorded in each case's audit record.

## 4.6 As built on Day 5 (decision D17)
| Step | Implementation | Code |
|---|---|---|
| Corpus | 40 FATF Recommendations (own paraphrase, 7 docs), typology notes with investigation steps, SAR guidance, policies (one superseded), past cases, adverse media | `data/corpus.py`, `data/documents.py` |
| Chunking | One chunk per `##` section, long sections split on paragraphs (≈ 450 words, one-paragraph overlap); title + heading prepended for embedding | `knowledge/chunking.py` |
| Embeddings | OpenAI `text-embedding-3-small`, cached in `embedding_cache.sqlite`; `hash-384` offline embedder in mock mode | `knowledge/embeddings.py` |
| Store | Qdrant embedded on disk (`data/generated/<size>/qdrant/`), or the server from `docker-compose.yml` when `QDRANT_URL` is set; collection `fincrime_kb_<size>` | `knowledge/index.py` |
| Hybrid search | BM25 top 20 + vector top 20, Reciprocal Rank Fusion (k = 60) | `knowledge/search.py`, `bm25.py` |
| Rerank | `gpt-4.1-mini` scores the fused top 20 (0–3) in one call; lexical fallback; `RERANKER=auto\|llm\|lexical\|none` | `knowledge/rerank.py` |
| ACL | Pre-filter in the Qdrant query and on the BM25 candidate set (roles, region, business unit, PEP clearance); a test checks both agree for every user; superseded versions excluded | `knowledge/acl.py` |
| GraphRAG | Entity linking (ids + fuzzy names) → 2-hop NetworkX graph with `MENTIONED_IN` document nodes → facts (risk paths, cycles, flows, relationships, documents), each with ids to cite → merged with hybrid passages | `knowledge/graphrag.py`, tool `graph_rag_search` |
| Citations | `DOC-xxxxx#section-slug` (the chunk id). The validator rejects a citation whose section is not a real chunk, that the user may not read, or that the agent never saw | `agents/schemas.py` |
| Versioning | Index version = hash of embedding model + chunk texts + ACLs, returned with every result and written to `kb_manifest.json`; the index rebuilds only when it changes | `knowledge/index.py` |
| Evaluation | 66 questions, Precision@5, Recall@5, MRR, NDCG@5 for BM25 / vector / hybrid / hybrid + rerank, plus an ACL leak and superseded check across all users | `knowledge/evaluation.py`, `fincrime eval-retrieval` |

Commands: `uv run fincrime index`, `uv run fincrime search "query" --user USR-001`, `uv run fincrime eval-retrieval`, `GET /knowledge/search?q=...`.
