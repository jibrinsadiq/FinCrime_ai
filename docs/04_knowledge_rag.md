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
