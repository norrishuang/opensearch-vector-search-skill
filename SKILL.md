---
name: opensearch-vector-search
version: 2.0.0
repository: https://github.com/norrishuang/opensearch-vector-search-skill
description: |
  Amazon OpenSearch vector search expert knowledge base, updated for OpenSearch 3.1-3.9. Guidance on vector search configuration, version-dependent capabilities (prefetch, 1/2/4-bit scalar quantization, half_float, disk-based search), cluster tuning, cost optimization, instance sizing, pricing estimation, and troubleshooting.

  **Use this Skill when**:
  (1) User asks about OpenSearch vector search (k-NN) configuration, HNSW parameter tuning, disk-based search, compression_level
  (2) User needs vector search cluster sizing, capacity planning, instance recommendations
  (3) User asks about quantization (1/2/4/16-bit SQ, half_float, bf16, legacy BQ, byte, PQ)
  (4) User needs to estimate OpenSearch vector search costs or query pricing
  (5) User asks which OpenSearch version to use for vectors, or what changed in 3.x
  (6) User mentions "vector database", "vector search", "k-NN", "knn_vector", "embedding search", "HNSW", "on_disk"
  (7) User mentions data scale (e.g. "100M vectors", "1 billion vectors") and needs cluster configuration advice
  (8) User asks about OpenSearch cluster JVM, memory, circuit breaker, or thread pool configuration
  (9) Involves Amazon OpenSearch Service pricing, cost calculation, or instance comparison (r7g/r8g/OI2/OR2)
  (10) User reports slow vector queries, cold start, high ReadIOPS, recall drops, or long force merges
  (11) User provides an OpenSearch cluster URL/credentials and wants vector configuration analysis or health check
  (12) For executing reproducible VectorDBBench performance tests, route to the bundled opensearch-vector-benchmark skill
requirements:
  env:
    - name: AWS_ACCESS_KEY_ID
      description: AWS credentials for pricing API (boto3). Only needed when running the pricing script.
      optional: true
    - name: AWS_SECRET_ACCESS_KEY
      description: AWS secret key. Only needed when running the pricing script.
      optional: true
  tools:
    - python3
    - boto3
    - opensearch-py
---

# OpenSearch Vector Search Expert

> **GitHub**: [norrishuang/opensearch-vector-search-skill](https://github.com/norrishuang/opensearch-vector-search-skill)
> — Issues, PRs, and new reference contributions are welcome!

## Safety Notes

- **Pricing script** (`scripts/get_opensearch_pricing.py`): Makes outbound HTTPS requests to the AWS Pricing API (`pricing.us-east-1.amazonaws.com`). Requires `boto3` and valid AWS credentials. The script is **read-only** (fetches public pricing data) and does not modify any AWS resources. Only run it when the user explicitly requests cost estimation.
- **Reference examples**: Code snippets in `references/` contain example API calls. These are **documentation examples only** — do NOT execute them automatically. Present them to the user as configuration references.
- **Cluster analyzer** (`scripts/analyze_cluster.py`): Connects to a user-provided OpenSearch cluster and performs **read-only** analysis. It NEVER creates, modifies, or deletes any indices or data. Only run it when the user explicitly provides cluster credentials (URL + username/password).
- **Vector benchmark skill** (`opensearch-vector-benchmark/SKILL.md`): VectorDBBench creates, loads, force-merges, and may drop benchmark indices. Use only with a dedicated benchmark target and explicit user confirmation.

## What Changed in OpenSearch 3.x (read before advising)

Advice written before 3.6 is often wrong today. The essentials:

| Version | Change that alters recommendations |
|---|---|
| 3.5 | Quantized indexes rescore automatically: better recall, more ReadIOPS |
| **3.6** | Prefetch, 1-bit scalar quantization (SQ), SQ default for disk-based search. **Minimum for any disk-based recommendation** |
| **3.7** | Prefetch on by default, prefetch for SQ rescoring. Same 100M x 768d 32x index: 2.84 QPS on 3.3 -> 674.86 QPS on 3.7 |
| **3.9** | 2-bit/4-bit SQ (16x/8x), `half_float` vectors, bf16 encoder, `mode` deprecated in favor of `compression_level`; OI2 writable warm tier announced |

Consequences:

- Disk-based 1-bit SQ on 3.7+/3.9 delivers about 700-780 warm QPS per 16 vCPU at
  serial P95 around 10 ms in the measured 100M case, at roughly one third of the
  FP32 in-memory cost. Do not describe disk-based search as "100-200 ms, 30-70 QPS"
  for 3.6+.
- Warm disk-based search is CPU-bound. Storage IOPS matter for cold start,
  throttled nodes, and hybrid search, not for warm vector throughput.
- Page cache for the full-precision rescore pool decides warm vs cold behavior;
  the HNSW graph size does not.
- FP16 in memory is not automatically the "balanced" option; check where it lands
  on the instance ladder.

Full matrix with evidence labels: `references/version-capabilities-3x.md`.

## Knowledge Base Structure

| Question Type | Reference File | Keywords |
|--------------|----------------|----------|
| Version capabilities, upgrade value, 3.x changes | `references/version-capabilities-3x.md` | version, 3.5, 3.6, 3.7, 3.9, upgrade, prefetch, deprecated |
| Vector search config, compression levels, cold start, monitoring, troubleshooting | `references/vector-search.md` | knn, hnsw, compression_level, on_disk, rescore, warmup, half_float |
| 1-bit SQ / 32x disk-based tuning and cost data | `references/quantization-1bit-32x.md` | 1-bit, SQ, 32x, oversample, r8g vs oi2, IOPS |
| Quantization options and memory formula | `references/quantization-techniques.md` | quantization, sq, bits, fp16, bf16, binary, byte, PQ |
| Guided capacity-planning intake | `references/capacity-planning-intake.md` | size cluster, estimate resources, not sure, options |
| Sizing method, cost drivers, large-scale lessons | `references/cost-optimization.md` | cost, pricing, instance, memory, page cache, shard size, 10B |
| Measured benchmarks with conditions | `references/performance-benchmarks.md` | benchmark, QPS, latency, recall, cold, hybrid |
| Cluster tuning, JVM, circuit breaker | `references/cluster-tuning.md` | JVM, heap, circuit breaker, node role, shards |
| Indexing, bulk load, shard layout | `references/indexing-strategies.md` | bulk, approximate_threshold, force merge, rollover |
| Query optimization (keyword, vector, hybrid) | `references/query-optimization.md` | query, filter, k per shard, hybrid, msm |
| Optimized instances (OR1/OR2/OM2/OI2) | `references/optimized-instances.md` | OR2, OM2, OI2, writable warm, NVMe |
| Live cluster analysis | `scripts/analyze_cluster.py` | analyze cluster, diagnose, review config |
| Execute a vector benchmark | `opensearch-vector-benchmark/SKILL.md` | VectorDBBench, benchmark |

## Core Workflows

### 0. Guide Users Who Have Not Supplied Enough Context

Do not expect the user to know OpenSearch terminology or to compose a complete
capacity-planning prompt.

When the request is broad, such as "help me design vector search", "estimate a
vector database cluster", or "what information do you need?", first offer this
short task menu:

1. Cluster resource and cost estimate
2. Vector index and algorithm design
3. Quantization/compression selection
4. Existing cluster review or troubleshooting
5. Performance benchmark planning
6. Version upgrade evaluation

Ask the user to reply with a number or describe the desired outcome. If their
intent is already clear, skip the menu and continue directly.

For resource estimates, read `references/capacity-planning-intake.md` and present
its guided input form. Accept option numbers, labels, natural-language answers, or
pasted values.

Interaction rules:

- Ask for missing inputs in one compact round instead of one question per turn.
- Mark only vector count and dimension as initially required. Ask the OpenSearch
  version in the same round because it gates the option set; if unknown, present
  options with their minimum version.
- Offer recommended defaults and an "unsure—recommend for me" choice.
- Never silently choose a lossy compression level, zero replicas, or an
  availability target. State the assumption and show at least one alternative.
- If the user cannot provide QPS, latency, growth, or recall targets, produce a
  preliminary range with explicit assumptions and list which inputs most affect it.
- Confirm the normalized inputs before presenting the final sizing calculation.
- Do not repeat the full form when the user has already supplied most fields.

### 1. Answering Vector Search Configuration Questions

1. Read `references/vector-search.md` (and `version-capabilities-3x.md` when the
   version matters).
2. Choose in-memory (1x/2x) or disk-based (4x-32x) search from QPS per node, tail
   latency, cold-start tolerance, recall, page cache vs rescore pool, and version.
   Vector count alone is not a threshold.
3. Provide mapping JSON. On 3.9 use `compression_level` (not `mode`); on 3.6-3.8
   add `mode: on_disk` for disk-based fields.
4. Use Faiss HNSW as the engine starting point. Select the space type from the
   embedding model; use `cosinesimil` only when the model or vector normalization
   supports it.
5. Label each statement as documented, measured, or inferred when it drives a
   decision.

### 2. Capacity Planning & Instance Sizing (Most Common Scenario)

After collecting and confirming inputs with `references/capacity-planning-intake.md`:

1. Read `references/cost-optimization.md`; for 32x also `quantization-1bit-32x.md`.
2. Calculate KNN memory with the official formula:
   ```
   KNN memory bytes = 1.1 × (d × bits_per_dimension / 8 + 8 × m) × vectors × (replicas + 1)

   bits_per_dimension: FP32 32 | FP16/half_float/bf16 16 | Lucene 4x ~8
                       4-bit SQ (8x, 3.9) 4 | 2-bit SQ (16x, 3.9) 2 | 1-bit SQ (32x) 1
   d = dimension, m = HNSW links (default 16)
   ```
   Graph links (`8 × m`) do not compress: at 768d, 1-bit total memory is 14.3x
   smaller than FP32, not 32x.
3. For disk-based options, also calculate the rescore pool and page-cache coverage:
   ```
   Rescore pool GiB = vectors × d × (4 for float | 2 for half_float) × (replicas + 1) ÷ 1024^3
   Page cache per node ≈ node_memory − JVM heap − KNN memory per node
   ```
   Coverage below 1 is normal; it means IOPS, warmup, and cold-start SLAs must be
   budgeted. It is a risk indicator, not a hard floor, unless the user sets one.
4. Calculate primary disk footprint and the shard/vCPU floor:
   ```
   Primary vector disk GiB = vectors × d × bytes_per_dimension ÷ disk_compression ÷ 1024^3
   Primary index GiB = (vector disk + non-vector) × storage_overhead_factor
   Primary shards = ceil(primary_index_GiB / target_primary_shard_GiB)   # 25-50, default 50
   Active shards = primary_shards × (replicas + 1)
   Required vCPU = ceil(active_shards / active_shards_per_vCPU)          # default 1
   ```
   Disk-based search keeps full-precision vectors on disk; do not divide the disk
   copy by the memory compression ratio.
5. Apply node memory rules:
   ```
   JVM heap = min(node_memory × 50%, 32 GiB)
   KNN available per node = (node_memory − heap) × 75%
   ```
6. Calculate independent node floors for each of three candidate instance types:
   ```
   Nodes by memory  = ceil(total KNN memory / KNN available per node)
   Nodes by CPU     = ceil(required vCPU / instance vCPU)
   Nodes by storage = ceil(total provisioned storage / EBS GiB per node)
   Nodes by QPS     = ceil(peak QPS / measured warm QPS per node)   # when known
   Final data nodes = max(memory, CPU, storage, QPS, HA)
   ```
   Report which constraint wins. Apply rule zero: an optimization lowers cost only
   if it acts on the winning constraint.
7. Use `scripts/estimate_vector_resources.py` for deterministic calculations
   (`--rescore-bytes-per-dimension`, `--peak-qps/--qps-per-node`,
   `--min-page-cache-coverage`, `--opensearch-version` cover the 3.x checks).
8. Keep workload, compression, shard, replica, and availability inputs identical
   across the three candidates.
9. Run the pricing script for current prices when cost is requested. Include only
   candidates that satisfy all floors, sorted by monthly total from high to low.

Without a workload benchmark, a labeled placeholder for warm disk-based 1-bit SQ
is about 700-760 QPS per 16 vCPU at k=100 (100M x 768d, 3.7/3.9). Never present it
as a guarantee.

### 3. Cost Estimation (with Real-Time Pricing)

1. Complete capacity planning above.
2. Run the pricing script:
   ```bash
   python3 scripts/get_opensearch_pricing.py --region <region> --instance-type <type>
   ```
3. Calculate monthly cost:
   ```
   Instance cost = unit_price × final_data_node_count
   EBS cost = provisioned GiB × GiB price + IOPS above the free baseline + throughput above the free baseline
   Total cost = Instance cost + EBS cost (+ data transfer when relevant)
   ```
   Replica copies are already included in node count; never multiply instance cost
   by `(replicas + 1)` again. The OpenSearch gp3 free IOPS/throughput baseline
   grows with volume size; recompute it per volume.
4. Present exactly three valid instance options ordered by estimated monthly cost
   (highest to lowest) when current pricing is available.
5. When the user has not fixed compression/mode, include at least one disk-based
   option (version permitting) and one in-memory option. On 3.9 add 16x/8x SQ or
   `half_float` 16x as the middle option instead of defaulting to FP16.
6. Recommend one option separately; do not assume the cheapest is best. If
   QPS/latency/recall evidence is missing, mark the recommendation provisional and
   name the option to benchmark first.
7. If pricing is unavailable, show three resource-valid candidates and label their
   cost order unverified. Do not invent prices.

### 4. Troubleshooting Workflow

1. Get the version, mapping (`data_type`, `compression_level`/`mode`, encoder and
   bits), `index.knn.memory_optimized_search`, and shard/replica counts.
2. Classify the symptom with the troubleshooting table in
   `references/vector-search.md` §9. Common 3.x findings:
   - single-digit disk-based QPS → version < 3.6 or prefetch disabled
   - slow first queries after restart/blue-green → cold page cache; warm with real
     queries (warmup API is not reliable on mos/1-bit paths)
   - QPS flat, CPU ~90% → add replicas/nodes; IOPS will not help
   - `IopsThrottle=1`, CPU low → raise gp3 IOPS, use OI2, or reduce shards (hybrid)
   - recall drop after quantization → raise `oversample_factor`, then 16x/8x SQ on 3.9
   - `graph_memory_usage` ≈ 0 → expected on 1-bit/disk-based/mos; monitor IO
   - force merge takes many hours → single-thread re-quantization; plan the window
3. Provide the fix as configuration for the user to apply; never change a cluster.

### 5. Live Cluster Analysis (When User Provides Cluster Credentials)

When the user provides an OpenSearch cluster URL and credentials, use the cluster
analyzer. This is **read-only** — never modify the cluster.

**Prerequisites**: User must explicitly provide:
- Cluster URL (e.g., `https://my-cluster.us-east-1.es.amazonaws.com`)
- Username and password (basic auth), OR `--no-auth` for clusters without authentication

**Workflow**:

1. **Ask for credentials** if not provided: URL, username, password
2. **Run cluster overview**:
   ```bash
   python3 scripts/analyze_cluster.py --url <url> -u <user> -p <pass> --action cluster-overview -f pretty
   ```
3. **Analyze a specific index**:
   ```bash
   python3 scripts/analyze_cluster.py --url <url> -u <user> -p <pass> --action index-detail --index <index_name> -f pretty
   ```
4. **Analyze shard distribution**:
   ```bash
   python3 scripts/analyze_cluster.py --url <url> -u <user> -p <pass> --action shard-analysis --index <index_name> -f pretty
   ```
5. **Run all analyses at once**:
   ```bash
   python3 scripts/analyze_cluster.py --url <url> -u <user> -p <pass> --action all --index <index_name> -f pretty
   ```
6. **Interpret the JSON output**: health and node utilization; vector field configs
   (engine, data type, compression level, encoder, mode); KNN memory and rescore
   pool estimates vs node memory; version-gated recommendations (disk-based below
   3.6, legacy BQ, deprecated `mode`, monitoring path).
7. **Provide actionable advice** with example mapping JSON; **NEVER execute write
   operations**.

**Cluster Analyzer Script Reference**:
```
Usage:
  python3 scripts/analyze_cluster.py --url <url> -u <user> -p <pass> [options]

Actions:
  --action cluster-overview   Cluster health, nodes, k-NN stats, and all k-NN index summary (default)
  --action index-detail       Vector config, KNN memory and rescore pool estimates for one index
  --action shard-analysis     Shard distribution and sizing for a specific index
  --action all                Run all analyses

Options:
  --index <name>     Target a specific index (required for index-detail and shard-analysis)
  --no-auth          Connect without authentication
  --verify-ssl       Verify SSL certificates (default: skip)
  --format pretty    Human-readable JSON output

Output: JSON with these top-level keys:
  - cluster_overview: health, version, nodes (memory/CPU/JVM), knn_stats
  - knn_indices: list of all k-NN enabled indices with vector field summaries
  - index_detail/index_details: vector field configs, memory estimates, search stats
  - shard_analysis/shard_analyses: shard distribution across nodes
  - recommendations: auto-generated optimization suggestions with severity levels
```

**Safety constraints**:
- The script is strictly **read-only** (GET/CAT APIs only)
- **NEVER** create, update, or delete indices, settings, or mappings
- If the user asks to apply changes, provide the exact API calls/JSON and let the user execute them

### Pricing Script Usage

```bash
python3 scripts/get_opensearch_pricing.py --region us-east-1
python3 scripts/get_opensearch_pricing.py --region us-east-1 --instance-type r8g.4xlarge
python3 scripts/get_opensearch_pricing.py --region us-east-1 --instance-type r8g.4xlarge --format json
```

Output fields: instance_type, vcpu, memory_gib, price_per_hour_usd, price_per_month_usd, network

## Recommended Defaults

Starting candidates when the user has not chosen. Confirm them or compare
alternatives before a final recommendation:

- **Version**: 3.9 for new clusters; 3.7 minimum for disk-based production; treat
  < 3.6 as "upgrade first" for any memory-starved or cost-driven design.
- **Engine/method**: Faiss HNSW, `m=16`, `ef_construction` 256 (3.9 default for
  8x+; 200-512 tested).
- **Similarity**: match the embedding model.
- **Compression ladder** (compare, never select silently):
  - quality-first: FP32 in memory (FP16/`half_float` only when it lands on a
    cheaper instance tier)
  - balanced (3.9): disk-based 16x (2-bit SQ) or 8x (4-bit SQ), or `half_float` 16x
  - cost-first (3.6+, 3.7+ preferred): disk-based 1-bit SQ, `compression_level: 32x`
  - legacy BQ: existing indexes only; migrate to SQ
- **Disk-based query defaults**: `ef_search` 100-200, `oversample_factor` 2.0 at
  32x, smallest acceptable `k`.
- **Storage (gp3)**: size IOPS for cold-start recovery and to avoid throttling at
  peak (16,000 on a 4xlarge in the measured case); leave throughput near the free
  baseline.
- **Instance family** (Gen 7+ only):
  - Vector search: r7g/r8g (r8g preferred)
  - Disk-based vectors with frequent rebuilds, cold-start sensitivity, hybrid
    search with distinct queries, or a growing warm tier: evaluate OI2 (3.9
    writable warm) against r8g + gp3
  - Write-heavy logs alongside vectors: OR2/OM2 for log nodes, r7g/r8g for vectors
  - Do NOT recommend r6g, r5, m5, c5, i3, or older families
- **Masters**: 3 dedicated, M or R family (not C); 4xlarge/8xlarge above 100 data
  nodes. Keep data nodes ≤ ~100, scale in multiples of 3.

### Instance Selection Decision Tree

```
Primarily vector search (k-NN)?
├─ YES
│  ├─ OpenSearch < 3.6 and data does not fit RAM → upgrade first, then size
│  ├─ Warm QPS per node within disk-based range and cost matters
│  │     → r8g + gp3 (IOPS for cold start), disk-based 1-bit SQ
│  │     └─ rebuild windows / cold-start SLA / hybrid IOPS-bound / warm tier growth → evaluate OI2
│  └─ Very high QPS, strict latency, RAM affordable → r8g in-memory FP32
├─ Mixed (logs + vectors) → OR2/OM2 for log nodes, r7g/r8g for vector nodes
└─ NO (logs/observability/analytics)
   ├─ Write-heavy → OM2
   ├─ Balanced → OR2 (S3 durability; benchmark, the "70% faster" claim was not reproduced)
   └─ Need NVMe IOPS → OI2
```

## Response Template

Organize cost/sizing answers in this structure:

1. **Normalized inputs and assumptions**: vector count, dimension, growth, OpenSearch
   version, search type and compression, QPS, latency, recall, query uniqueness,
   replicas, region
2. **Version gates**: which options the version allows and why
3. **Storage and shard calculation**: vector disk + non-vector → primary index →
   primary shards → active shards
4. **Resource constraints**: nodes by KNN memory, CPU/shards, storage, QPS, and
   availability; rescore pool and page-cache coverage for disk-based options;
   winning constraint
5. **Three instance options, cost high to low**: instance × node count, per-node
   vCPU/RAM, winning constraint, EBS and IOPS per node
6. **Cost estimation**: instance + EBS (storage, IOPS, throughput) = monthly total;
   prices current or unverified
7. **Alternatives and sensitivity**: at least one quality-first and one cost-first
   option when the user did not fix compression/mode
8. **Evidence and next validation**: which numbers are measured, documented, or
   inferred; warm benchmark with distinct queries, cold-start test, recall on
   production data (and radial recall if used)
