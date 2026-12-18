# OpenSearch 1-Bit Scalar Quantization (32x Disk-Based)

Use this reference for the 1-bit, 32x disk-based scenario. Do not generalize its
settings or benchmark results to FP16, Lucene 4x, legacy binary quantization (BQ),
or the 3.9 2-bit/4-bit SQ levels, which have not been benchmarked here.

## Terminology and Version Boundary

- OpenSearch 3.6 introduced 1-bit scalar quantization (SQ) and made SQ the default
  for disk-based search. 3.7 enabled prefetch by default and added prefetch to the
  SQ rescoring path. Treat 3.6 as the minimum and 3.7+ as the production floor.
- 1-bit quantization uses memory-optimized search by design [docs].
- 3.9 deprecates `mode`. `compression_level: 32x` alone selects 1-bit SQ for
  `float`; for `half_float`, 1-bit is `compression_level: 16x`.
- 3.9 default `ef_construction` and `ef_search` for 8x/16x/32x are 256. The
  default rescore `oversample_factor` for 32x is 2.0.
- The explicit encoder name is `sq`, not `binary`:

```json
{
  "type": "knn_vector",
  "dimension": 768,
  "space_type": "cosinesimil",
  "method": {
    "name": "hnsw",
    "engine": "faiss",
    "parameters": {
      "encoder": { "name": "sq", "parameters": { "bits": 1 } },
      "ef_construction": 256,
      "m": 16
    }
  }
}
```

Field-level form (3.9; on 3.6-3.8 add `"mode": "on_disk"`):

```json
{
  "type": "knn_vector",
  "dimension": 768,
  "data_type": "float",
  "compression_level": "32x",
  "space_type": "cosinesimil"
}
```

Check the created mapping and the OpenSearch version. Do not label a run as 1-bit
SQ merely because its domain or benchmark label contains `ondisk`.

## Memory Model

```text
KNN memory bytes = 1.1 * (dimension / 8 + 8 * m) * vectors * (replicas + 1)
Rescore pool bytes = vectors * dimension * 4 * (replicas + 1)   # float
                   = vectors * dimension * 2 * (replicas + 1)   # half_float (3.9)
```

For 100M vectors, 768 dimensions, `m=16`, 0 replicas:

- 1-bit code 96 B + HNSW links 128 B; KNN memory = 1.1 x 224 x 100M = **22.9 GiB**
- Rescore pool = 100M x 768 x 4 B = **286.1 GiB** (measured index store 310.6 GiB;
  about 92% of it is the full-precision vectors)

The rescore pool, not the graph, determines page-cache demand. A 128 GiB node
caches well under half of this pool, which is why cache warmth swings performance
by orders of magnitude. With `half_float` 16x on 3.9 the pool would be about
143 GiB [inferred, untested].

## Measured Results (LAION 100M x 768d, cosine, m=16)

### 3.3 vs 3.7 on the same hardware (2026-08)

Single node, 123.6 GiB RAM, 16 vCPU, 12 shards, 0 replicas, `ef_construction=200`,
warm cache, k=100, `ef_search=200`, oversample 2:

| Version | Max QPS | Serial P95 | Recall@100 |
|---|---:|---:|---:|
| 3.3 (no prefetch) | 2.84 | 913 ms | 0.9494 |
| 3.7 (prefetch on) | **674.86** | **10.6 ms** | 0.9525 |

Parameter sweep on 3.7:

| k | ef_search | Oversample | Max QPS | Recall | Serial P95 |
|---:|---:|---:|---:|---:|---:|
| 100 | 200 | 2 | 674.86 | 0.9525 | 10.6 ms |
| 10 | 200 | 2 | 780.95 | 0.9546 | 8.6 ms |
| 100 | 800 | 2 | 376.90 | 0.9617 | 14.4 ms |
| 100 | 800 | 1 | 389.57 | 0.9342 | 13.7 ms |

At concurrency 120 the 3.7 node delivered the same ~675 QPS with average latency
177 ms: one 16-vCPU node saturates near this point.

### Scale-out on 3.7 with memory-optimized search (2026-09)

Same index, `ef_search=100`, oversample 2, k=100:

| Topology | Total RAM | Warm QPS (concurrency 100) | Serial avg | CPU peak |
|---|---:|---:|---:|---:|
| 1 x r8g.4xlarge | 123.6 GiB | 93.79 | 21.1 ms | 16% |
| 3 x r8g.2xlarge | 185.0 GiB | **771.35** | 11.4 ms | 85-93% |

1.5x vCPU and RAM gave 8.22x QPS because more of the rescore pool fit in page
cache and the bottleneck moved from disk I/O to CPU. The single-node run here was
much slower than the 2026-08 single-node run, so the warm state and IOPS must be
reported with every number.

### r8g vs oi2 on 3.9, and gp3 IOPS (2026-12)

`ef_search=100`, k=100, oversample 2, single node, warm, concurrency 80/100/120:

| Configuration | QPS @ 120 | P99 @ 120 | Serial p50 | Recall@100 |
|---|---:|---:|---:|---:|
| r8g.4xlarge 3.9, gp3 4,500 IOPS / 250 MiB/s | 305.7 | 0.823 s | 10.6 ms | 0.9369 |
| r8g.4xlarge 3.9, gp3 16,000 IOPS / 1,000 MiB/s | **766.6** | 0.198 s | 9.4 ms | 0.9327 |
| oi2.4xlarge 3.9, local NVMe | 761-767 | 0.195-0.235 s | 8.7-9.2 ms | 0.9351-0.9360 |
| r8g.4xlarge 3.7, gp3 16,000 IOPS | 720-728 | 0.205-0.207 s | 9.3-9.5 ms | 0.9356-0.9365 |

- At 4,500 IOPS the r8g node showed `IopsThrottle=1` with CPU 3-19%. After the
  online change to 16,000 IOPS it matched oi2, and CPU reached about 90%.
- The IOPS and cache-warming effects could not be separated, and no level between
  4,500 and 16,000 was tested.
- After the change ReadIOPS fell to about 2,800 because the cache was warmer. Do
  not size IOPS from the ReadIOPS peak of a warm run.

### Cold start and IOPS (2026-09, 3 x 2xlarge, 3.7)

| Phase | `kb/query` | Gain from gp3 4,500 -> 12,000 IOPS |
|---|---:|---|
| Cold (after node replacement) | > 1,000 | 5.92x at concurrency 100 (2.96 -> 17.50 QPS) |
| Half warm | 5-10 | 3.76x -> 1.07x |
| Warm (290k queries executed) | < 0.5 | 1.02-1.04x (none) |

Cold serial P99 improved only 1.28x. Cold reads were 4.35 KB per I/O and
throughput utilization 11.8%, so raise IOPS, not throughput.

## Cost Comparison (100M x 768d, us-east-1, on-demand, 730 h)

Prices refreshed with `scripts/get_opensearch_pricing.py` on 2026-12-18:
r8g.4xlarge $1,142.45/month, r8g.16xlarge $4,569.07, oi2.4xlarge $1,703.64.

| Option | Deployment | KNN memory | Storage | Monthly estimate | Warm QPS evidence |
|---|---|---:|---|---:|---|
| FP32 in memory | 1 x r8g.16xlarge | 327.8 GiB | ~50 GB gp3 | ~$4,580 | ~2,300 (other source, not same run) |
| FP16 in memory | 3 x r8g.4xlarge | 170.5 GiB | ~50 GB gp3 | ~$3,440 | ~800-1,093 (other source) |
| 1-bit SQ, r8g + gp3 16k IOPS | 1 x r8g.4xlarge, 1,000 GiB gp3 | 22.9 GiB | 1,000 GiB | **$1,416.45** | 759-767 (3.9) |
| 1-bit SQ, oi2 | 1 x oi2.4xlarge | 22.9 GiB | 3,750 GB NVMe included | $1,703.64 | 761-767 (3.9) |

gp3 pricing caveat: the free baseline scales with volume size on OpenSearch
Service (a 1,000 GiB volume includes 3,000 IOPS and 250 MiB/s; larger volumes get
3 IOPS per GiB). The r8g line uses storage $122.00 + extra IOPS $104.00 + extra
throughput $48.00. Capacity-matched to OI2 (3,493 GiB), r8g costs $1,644.76, 3.6%
below OI2. Refresh IOPS/throughput unit prices before quoting.

Caveats for every citation:

1. Only the 1-bit rows were measured on the same index; FP32/FP16 throughput came
   from other runs or estimates.
2. Cross-column recall used different settings; do not claim 1-bit beats FP32.
3. Exclude commitment discounts, cross-AZ replicas, snapshots, and data transfer,
   or add them explicitly.
4. Results below 3.6 do not apply (2.84 QPS on 3.3).

## Recommendation Rules

- Default cost-first path for new deployments on 3.7+ (3.9 preferred): 1-bit SQ,
  `ef_search` 100-200, `oversample_factor` 2, k as small as possible.
- Start from about 700-760 warm QPS (k=100) per 16 vCPU for capacity planning, then
  benchmark. Scale beyond with replicas or nodes; client concurrency alone only
  adds latency.
- On gp3, provision IOPS for cold-start recovery and to avoid throttling at warm
  peak (16,000 for a 4xlarge in the measured case). Leave throughput near the
  free baseline unless measurements show otherwise.
- Prefer OI2 over r8g + gp3 only when local NVMe changes the outcome: faster
  rebuilds (1 h 56 min vs ~9 h 35 min import at 4,500 IOPS), cold-start
  sensitivity, large warm data, or the 3.9 writable warm tier. Otherwise r8g is
  equal in warm throughput and slightly cheaper.
- Reindex when moving from BQ to SQ; the encoder is an index-time choice.
- Validate top-k recall, QPS, P95/P99, `kb/query`, ReadIOPS/IopsThrottle, and
  warmup duration on production-shaped data with distinct queries.
- Test radial or `min_score` recall separately for deduplication workloads.
- Never extrapolate the single-node 100M QPS linearly to billion-scale fan-out.
