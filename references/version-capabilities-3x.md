# OpenSearch 3.1 - 3.9 Vector Capability Matrix

Read this file before any sizing, cost, configuration, or troubleshooting answer
whose recommendation depends on the OpenSearch version. Ask for the version when
it is unknown; several options in this skill are unusable or behave differently
below a version boundary.

Evidence labels used below:

- **[docs]** official OpenSearch documentation (checked 2026-12-18)
- **[measured]** internal benchmarks summarized in this skill's references
- **[inferred]** derived from the two sources above; verify before quoting as fact

## 1. Version Timeline

| Version | Vector change | Effect on decisions | Evidence |
|---|---|---|---|
| 3.1 | Legacy binary quantization (BQ) runs pure Faiss ANN; no automatic rescore | Recall limited by quantization error; ReadIOPS near zero | [measured] |
| 3.3 | No `knn.feature.prefetch.enabled` setting | Memory-starved disk-based search is unusable: 100M x 768d, 32x, 1 x r8g.4xlarge = **2.84 QPS**, serial P95 0.913 s | [measured] |
| 3.5 | `NativeEngineKnnVectorQuery`: quantized indexes rescore by default | Higher recall, but every query reads full-precision candidates from disk (about 61 KB/query for k=10, 768d, oversample 2). Evaluate ReadIOPS before upgrading from 3.1 | [measured] |
| 3.5 | FP16 + `memory_optimized_search` on 10M x 768d: `ef_search` had no effect on recall or QPS | Applies only to FP16 + mos on 3.5. Do not carry it to 1-bit SQ on 3.6+ | [measured] |
| **3.6** | **Prefetch** (`knn.feature.prefetch.enabled`), **1-bit scalar quantization (SQ)**, disk-based default quantization becomes SQ, Faiss reads quantized flat vectors from the graph file, Zstd vector metadata | Minimum version for any disk-based recommendation. 1-bit SQ vs old BQ: recall +24%, latency -15% (release notes) | [docs] [measured] |
| **3.7** | Prefetch enabled by default; prefetch for Faiss SQ rescoring (#3302); SIMD bulk scoring on the memory-optimized path (#3285); `docvalue_fields` vector retrieval 5.5x faster than `_source` (768d, k=1000); hybrid optimizer adds z_score and RRF; SQL `vectorSearch()` | Same 100M x 768d 32x index as the 3.3 row: **674.86 QPS**, serial P95 10.6 ms, recall unchanged. Recommended floor for disk-based production | [measured] [docs] |
| 3.8 | Lucene 10.5 | Impact on vector search not isolated | [measured, unattributed] |
| **3.9** | **2-bit and 4-bit SQ** (16x / 8x, HNSW only); **`half_float`** vector data type (1x and 16x); **bf16** 16-bit encoder; `mode` **deprecated** in favor of `compression_level`; 8x/16x/32x default `ef_construction` and `ef_search` = 256; `knn_vector` dynamic mapping (`knn.dynamic_mapping.enabled`) | Fills the SQ gap between 1-bit and 16-bit, halves full-precision rescore storage with `half_float`, simplifies mappings | [docs] |
| 3.9 | AWS trillion-scale vector announcement (2026-11-29): OI2 writable warm tier (local NVMe cache, up to 5x cache size per warm node), `half_float` rescoring vectors, 1-bit + rescore, memory-optimized search | New tiering option for growing warm vector data; not yet benchmarked in this skill | [docs, announcement] |
| 3.9 | Same 100M x 768d 32x index: r8g.4xlarge with gp3 16,000 IOPS 759-767 QPS; oi2.4xlarge 761-767 QPS; r8g 3.7 5-7% lower | Steady state is CPU-bound once storage is not throttled. The 3.7 vs 3.9 gap is not attributable to the version (single 30 s windows, different index build history) | [measured] |

Versions 3.2 and 3.4 have no vector change recorded in the evidence base. Do not
invent features for them; check the release notes when a user is on either.

## 2. Compression Levels in 3.9

Source: Memory-optimized vectors and Faiss scalar quantization docs [docs].

| `compression_level` | Engines | `float` quantization | `half_float` quantization | Search type |
|---|---|---|---|---|
| 1x | faiss, lucene | none (32-bit) | none (16-bit) | in-memory |
| 2x | faiss | 16-bit (fp16 or bf16) | not supported | in-memory |
| 4x | lucene | 7-bit | not supported | disk-based |
| 8x | faiss, lucene | 4-bit SQ | not supported | disk-based |
| 16x | faiss, lucene | 2-bit SQ | 1-bit SQ | disk-based |
| 32x | faiss, lucene | 1-bit SQ | not supported | disk-based |

Default rescore `oversample_factor` [docs]: 32x = 2.0; 16x = 1.0; 8x = 1.0;
4x = 3.0 below 768 dimensions, 2.0 for 768-999, 1.0 for 1,000+; 2x = no default
rescoring. First-pass candidates are clamped to 100-10,000.

Rules that follow from the table:

- `compression_level` 4x and above is disk-based search: quantized codes and the
  HNSW graph are searched first, then candidates are rescored with full-precision
  vectors read from disk. Disk-based search supports only `float` and `half_float`.
- With `compression_level` set, do not also set an `encoder` in `method`.
- Radial search is not supported for 4x disk-based fields.
- 1-bit, 2-bit, and 4-bit SQ support HNSW only; IVF needs 16-bit.
- 1-bit quantization uses memory-optimized search by design [docs].
- Before 3.9, `sq` accepted only `bits` 1 and 16. A 8x/16x field created on
  3.6-3.8 therefore could not be SQ; verify its encoder from `GET <index>/_mapping`
  before comparing it with a 3.9 index [inferred].

## 3. Upgrade Value by Starting Version

| Current version | Workload | What upgrading buys | Priority |
|---|---|---|---|
| < 3.6 | disk-based / on-disk / memory-starved | Prefetch: 237x QPS in the measured 100M case | **Blocker**: upgrade before any capacity change |
| 3.5 | BQ in memory, IOPS-sensitive | 3.6+ prefetch absorbs rescore I/O; 1-bit SQ beats low-bit BQ | High |
| 3.1 | BQ in memory | 3.5+ adds automatic rescore (recall up, ReadIOPS up). Go straight to 3.7+ | High |
| 3.6 | disk-based | 3.7 enables prefetch by default and adds SQ rescoring prefetch | Medium: verify `knn.feature.prefetch.enabled=true` |
| 3.7 | 1-bit SQ is enough | 3.9 measured +5-7% steady QPS, not attributable | Low; upgrade for features, not throughput |
| 3.7 | 1-bit recall too low, or FP16 in memory too expensive | 3.9 2-bit/4-bit SQ or `half_float` | Medium-high |
| any | FP32/FP16 fully in memory, RAM sufficient | Prefetch gives about 2x at most where memory is constrained; nothing where it is not | Low |

Quantization and storage encoding are index-time properties. Every change in
encoder, bits, `compression_level`, or `data_type` requires reindexing, normally
into a new index behind an alias.

## 4. How the 3.x Capabilities Change Recommendations

Older guidance in this skill (and much public guidance) predates 3.6. Replace it
as follows:

| Old guidance | Current guidance (3.6+, preferably 3.7+/3.9) |
|---|---|
| Disk mode means 100-200 ms latency and 30-70 QPS | Warm 3.7/3.9: 1 x r8g.4xlarge, 100M x 768d, 32x: 675-780 QPS, serial P95 8.6-10.6 ms, about 200 ms P95 only at concurrency 120. Cold start remains slow |
| Consider disk mode above 50M vectors | Vector count is not a threshold. Decide on QPS per node, tail latency, cold-start tolerance, working set vs page cache, and version |
| Byte/FP16 is the safe production default | At 100M x 768d FP16 lands between instance sizes and had the lowest QPS per dollar (328 vs 594 for 32x disk-based). Compare FP32 in memory with disk-based 32x first, then 16x/8x on 3.9 |
| Use binary quantization for 32x | Use 1-bit SQ (`compression_level: 32x`, or `encoder.name: sq`, `bits: 1`). Low-bit BQ is legacy |
| If 1-bit recall is too low, use 2-bit/4-bit BQ | On 3.9 use 2-bit SQ (16x) or 4-bit SQ (8x). Before 3.9 the only fallback was BQ or 16-bit |
| Raise `ef_search` to raise recall | On disk-based 32x, keep `ef_search` low (100-200) and use `oversample_factor` (2) for recall |
| Use the warmup API after restart | On memory-optimized/1-bit paths the warmup API opens readers but does not warm data pages and cannot be cancelled; warm with real query traffic |
| Monitor `KNNGraphMemoryUsage` | On 1-bit, disk-based, mos, or Lucene paths, k-NN graph memory metrics stay near 0; monitor ReadIOPS, IopsThrottle, latency, and kb/query |
| Add IOPS to raise disk-mode throughput | IOPS buys cold-start recovery and relieves throttled nodes; warm steady state is CPU-bound |
| `mode: on_disk` | `compression_level: 32x` (3.9 deprecates `mode`; existing mappings keep working) |

## 5. Checks Before Recommending a Version-Dependent Option

```http
GET /                                              # version.number
GET /_cluster/settings?include_defaults=true&filter_path=**.knn*   # prefetch flag, circuit breaker
GET /<index>/_mapping                              # data_type, compression_level, mode, encoder
GET /<index>/_settings?include_defaults=true&filter_path=**.knn*   # memory_optimized_search, approximate_threshold
```

Record engine, data type, `compression_level`/`mode`, encoder and bits, and
`index.knn.memory_optimized_search` for every vector field. Results from one
combination do not transfer to another; a benchmark label such as "ondisk" is
not proof of the encoder.
