# Vector Search and k-NN Configuration (OpenSearch 3.x)

Version-dependent behavior is summarized in `version-capabilities-3x.md`. Read it
first when the user's OpenSearch version is known or matters to the answer.

## 1. Choose the Search Type First

OpenSearch 3.9 selects in-memory or disk-based search through
`compression_level` [docs]:

| Search type | `compression_level` | What stays in memory | What is read from disk at query time |
|---|---|---|---|
| In-memory | 1x, 2x | full vectors (32-bit or 16-bit) + HNSW graph | nothing for the vector phase |
| Disk-based | 4x, 8x, 16x, 32x | quantized codes + HNSW graph | full-precision vectors of `k x oversample_factor` candidates (rescore) |
| Exact k-NN | n/a | no graph | all candidate vectors (brute force) |

The mapping parameter `mode` (`in_memory` / `on_disk`) is deprecated in 3.9.
Existing mappings keep working; new mappings should set `compression_level`.
`mode: on_disk` without a level means 1-bit (32x for `float`, 16x for
`half_float`).

Decision inputs, in order of influence:

1. **OpenSearch version.** Disk-based search below 3.6 is not a production option
   for memory-starved data (100M measurement: 2.84 QPS on 3.3 vs 674.86 on 3.7).
2. **Peak QPS per node and tail latency.** Warm 32x on 1 x r8g.4xlarge (16 vCPU)
   saturated at about 675 QPS (k=100) to 780 QPS (k=10) on 3.7 and about 760 QPS
   (k=100) on 3.9. Beyond that, add replicas or nodes.
3. **Cold-start tolerance.** Disk-based and memory-optimized paths depend on the
   OS page cache; a fully cold node was measured 261x slower than warm.
4. **Working set vs page cache.** Rescore reads full-precision vectors. Their
   size, not the graph size, sets page-cache demand.
5. **Recall target**, validated on the user's data.

Do not use vector count alone as the selection threshold.

## 2. Recommended Mappings

### 2.1 Disk-based 1-bit SQ (cost-first default on 3.6+, preferably 3.7+)

```json
PUT /my-vectors
{
  "settings": {
    "index": {
      "knn": true,
      "number_of_shards": 12,
      "number_of_replicas": 1
    }
  },
  "mappings": {
    "properties": {
      "embedding": {
        "type": "knn_vector",
        "dimension": 768,
        "data_type": "float",
        "space_type": "cosinesimil",
        "compression_level": "32x",
        "method": {
          "name": "hnsw",
          "engine": "faiss",
          "parameters": { "m": 16, "ef_construction": 256 }
        }
      }
    }
  }
}
```

- On 3.6-3.8 use `"mode": "on_disk", "compression_level": "32x"` if the cluster
  rejects the form without `mode`.
- The space type must match the embedding model. Use `cosinesimil` only when the
  model is trained for cosine or vectors are normalized; otherwise use
  `innerproduct` or `l2` as the model documents.

### 2.2 Disk-based with `half_float` storage (3.9+)

`half_float` stores FP16 natively (2 bytes/dimension, values in
[-65504, 65504]). For `half_float`, `16x` means 1-bit SQ in memory and FP16
full-precision vectors on disk [docs].

```json
"embedding": {
  "type": "knn_vector",
  "dimension": 768,
  "data_type": "half_float",
  "space_type": "cosinesimil",
  "compression_level": "16x",
  "method": { "name": "hnsw", "engine": "faiss" }
}
```

Expected effect [inferred, not benchmarked here]: in-memory codes stay the same as
`float` 32x, while the rescore pool halves (100M x 768d: 286 GiB to about
143 GiB), so a node of the same size caches about twice the fraction of the
working set. Recall impact of FP16 rescoring must be measured. `half_float` does
not support nmslib, IVF, or trained models, and does not accept an `encoder`.

### 2.3 Disk-based 2-bit / 4-bit SQ (3.9+)

Use when 1-bit recall is insufficient on the user's data. 16x = 2-bit, 8x = 4-bit
for `float`. Defaults: `ef_construction` and `ef_search` 256; default
`oversample_factor` 1.0 for both. Benchmark against 32x with oversample 2 before
assuming the larger code wins; no measured comparison exists in this skill.

### 2.4 In-memory FP32 / FP16 / BF16

```json
"embedding": {
  "type": "knn_vector",
  "dimension": 768,
  "space_type": "cosinesimil",
  "method": {
    "name": "hnsw",
    "engine": "faiss",
    "parameters": {
      "m": 16,
      "ef_construction": 256,
      "encoder": { "name": "sq", "parameters": { "bits": 16, "type": "fp16", "clip": false } }
    }
  }
}
```

- Omit the encoder for FP32.
- `type: bf16` (3.9+) accepts any finite float32 value with lower precision than
  fp16; `clip` must not be `true` with bf16; bf16 indexes always build locally (no
  remote index build).
- In 3.9 `data_type: half_float` with `compression_level: 1x` is an alternative
  way to hold FP16 vectors in memory.

### 2.5 Legacy encoders

- `encoder.name: binary` (BQ, bits 1/2/4/8) is the pre-3.6 low-bit path. For new
  indexes use SQ; migrating requires reindex.
- `data_type: byte` (pre-quantized int8 from the model, e.g. Cohere byte
  embeddings) remains valid for in-memory Faiss/Lucene.
- `engine: nmslib` is deprecated. Use Faiss.

## 3. HNSW and Query Parameters

| Parameter | Starting point | Notes |
|---|---|---|
| `m` | 16 | Graph links cost `8 x m` bytes/vector regardless of quantization. At 768d/32x they are 57% of KNN memory |
| `ef_construction` | 256 (3.9 default for 8x+); 200-512 tested | Higher improves graph quality and slows build/merge |
| `ef_search` (disk-based) | 100-200 | Measured on 3.7 32x: 800 -> 200 raised QPS 79% while recall fell only 0.9617 -> 0.9525 at oversample 2 |
| `oversample_factor` (32x) | 2.0 (default) | Main recall lever on disk-based search. 800/1 gave 0.9342; 200/2 gave 0.9525 |
| `ef_search` (in-memory FP32/FP16, mos off) | 100-200 | Standard HNSW tradeoff |
| `k` | as small as the application allows | k=10 vs k=100 on 32x: +15% QPS, -17% latency |

Query example:

```json
GET /my-vectors/_search
{
  "size": 10,
  "query": {
    "knn": {
      "embedding": {
        "vector": [0.1, 0.2, 0.3],
        "k": 10,
        "method_parameters": { "ef_search": 200 },
        "rescore": { "oversample_factor": 2.0 }
      }
    }
  }
}
```

OpenSearch `k` is the number of neighbors returned per shard, not a global top-k
like Elasticsearch's `knn.k`. Size `k`, filters, and `size` with that in mind.

`memory_optimized_search` caveats with limited scope:

- FP16 + mos on 3.5: `ef_search` did not change recall or QPS.
- FP32 + mos with narrow radial (`min_score`) search: recall fell from about 99.7%
  to 55-90% (Lucene `RadiusVectorSimilarityCollector` stopping rule).
- 1-bit SQ uses mos internally, yet `ef_search` was effective on 3.7. Radial
  recall on 1-bit SQ is untested: measure it separately for dedup or threshold
  workloads instead of assuming either outcome.

## 4. Exact k-NN for Small Partitions

For tens of thousands of vectors per tenant/partition with 100% recall required:

| Path | Setup | Off-heap graph memory |
|---|---|---|
| Script score | `index.knn: false` + `knn_score` script | none |
| `approximate_threshold` | `index.knn: true` with a threshold above the partition size | graph build skipped for small segments |
| Plain float field | no `index.knn`; query by script score | none |

Force merge to one segment and pre-filter by tenant. Reference estimate for 27K x
512d: P50 10-50 ms, P99 20-80 ms after force merge. `index.knn` is static, so
switching requires reindex or ISM rollover.

## 5. Bulk Import Sequence

```text
1. index.knn.advanced.approximate_threshold = -1   # skip graph build during load
   refresh_interval = 60s or -1, number_of_replicas = 0
2. bulk load (parallel clients; watch data-node CPU and IopsThrottle)
3. approximate_threshold = 0                        # restore graph build
4. force merge (max_num_segments sized to shard)    # builds graphs
5. restore refresh_interval and replicas
6. warm with real query traffic
```

Measured 100M x 768d 32x: import took 1 h 56 min on oi2.4xlarge (local NVMe) and
about 9 h 35 min on r8g.4xlarge with gp3 at 4,500 IOPS (`IopsThrottle=1`
throughout). Force merge took 13-16 h on one node; hot threads showed one merge
thread per shard re-running 1-bit quantization (`OptimizedScalarQuantizer`), so
it is CPU-bound and more IOPS barely helps. Plan rebuild windows accordingly.
GPU-accelerated remote index build reduced a 100M x 768d build from 56,271 s to
31,037 s (1.81x) in an earlier test; query performance is unaffected.

## 6. Cold Start and Warmup

Disk-based and mos indexes are cold after restart, blue/green deployment, node
replacement, snapshot restore, or long idle periods.

| State | `kb/query` (disk read per shard query) | Example (100M, 3.7, 32x, 3 x 2xlarge) |
|---|---:|---|
| Cold | > 1,000 | 2.96 QPS at concurrency 100, serial 208.9 ms |
| Half warm | 5-10 | IOPS still matters |
| Warm | < 0.5 | 771-893 QPS, serial 8.8-11.4 ms |

- Warm by **query count** (tens of thousands of distinct queries), not by a fixed
  number of rounds or minutes. Discard the first run in benchmarks.
- On mos/1-bit paths the warmup API (`GET /_plugins/_knn/warmup/<index>`) only
  opens readers; on a 310 GiB index it ran for an estimated 15 hours, could not be
  cancelled, and timed out at the load balancer. Use real traffic.
- Size cold-start SLAs on P99. Raising gp3 IOPS 4,500 -> 12,000 improved cold
  concurrency-100 QPS 5.92x but serial P99 only 1.28x.
- Add blue/green deployments to the change list that triggers a full cold start.

## 7. Monitoring by Path

| Path | Reliable signals | Misleading signals |
|---|---|---|
| Faiss in-memory, mos off | `_plugins/_knn/stats` `graph_memory_usage`, `indices_in_cache`, `eviction_count`; CloudWatch `KNNGraphMemoryUsagePercentage`, `KNNEvictionCount` | none |
| 1-bit SQ, disk-based, mos on, Lucene engine | `ReadIOPS`, `IopsThrottle`, read latency, search latency, `kb/query`, CPU | `graph_memory_usage` stays near 0; `KNN*` alarms never fire |

`SysMemoryUtilization` is normally high because of page cache; do not alarm on it
alone. The k-NN circuit breaker is a ceiling, not a reservation; when it trips,
graphs are evicted LRU and latency collapses.

## 8. Hybrid Search (BM25 + k-NN)

- Measured on a 41M-document, 1024d index: hybrid search with distinct queries
  reached 93.2 QPS on oi2.4xlarge vs 31.4 on r8g.4xlarge. r8g was capped by gp3
  16,000 IOPS (disk 100% busy, CPU 36%) from 4 client threads.
- Each shard-level hybrid query issued about 70 random reads; total reads scale
  with shard count. Fewer, larger shards reduce IOPS demand for hybrid search.
- With repeated queries the same clusters reached 502-621 QPS, so capacity tests
  must use distinct queries.
- Use the hybrid query with a normalization or `score-ranker-processor` (RRF)
  search pipeline. 3.7 adds z_score and RRF to the hybrid optimizer.

## 9. Troubleshooting Quick Reference

| Symptom | Likely cause | Check / fix |
|---|---|---|
| Disk-based QPS in single digits, warm | Version < 3.6 or prefetch disabled | `GET /` version; `knn.feature.prefetch.enabled` |
| First queries after restart take seconds | Cold page cache | `kb/query`; warm with traffic; raise IOPS only to shorten recovery |
| QPS flat while concurrency rises, CPU ~90% | Node CPU saturated (warm steady state) | Add replicas/nodes or larger instances; IOPS will not help |
| ReadIOPS pinned at the gp3 limit, `IopsThrottle=1`, CPU low | EBS throttle | Raise gp3 IOPS (up to 16,000), or local NVMe (OI2), or fewer shards for hybrid |
| Recall drops after moving to 32x | Quantization error | Raise `oversample_factor` first, then try 16x/8x SQ on 3.9 |
| `graph_memory_usage` ~0 while memory looks full | mmap/page-cache path | Expected on 1-bit/disk-based/mos; use IO metrics |
| Rescore added ReadIOPS after 3.1 -> 3.5 upgrade | Automatic rescore | Expected; upgrade to 3.7+ for prefetch, or `rescore: false` per query if recall allows |
| `explain` shows only Approximate-NN | `explain` does not show rescore | Use `_nodes/hot_threads` |
| Force merge takes many hours | Single-thread re-quantization per shard | Plan the window; more IOPS does not help |
