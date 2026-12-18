# OpenSearch Vector Search Performance Benchmarks

Every number below carries its conditions. Do not compare rows that differ in
version, dataset, warm state, storage, or query uniqueness without saying so.
Section 1-5 are OpenSearch 3.x measurements (2026). Section 6 keeps earlier
in-memory measurements whose OpenSearch version was not recorded.

## How to Read and Produce Benchmarks

- **Report the warm state.** Disk-based and memory-optimized results depend on page
  cache warmth; cold vs warm differed 261x on the same index. Report `kb/query`
  (disk read per shard query: cold > 1,000, half warm 5-10, warm < 0.5).
- **Warm by query count.** Steady state needed tens of thousands of queries; 150k
  queries later `kb/query` was still falling slowly. Discard the first run.
- **Use distinct queries for capacity.** Repeating a small query set inflated
  keyword QPS about 5x and hybrid QPS 7-16x.
- **Report recall with every QPS number** and the `ef_search`, `oversample_factor`,
  `k`, shard count, and replica count.
- **Record storage throttling** (`IopsThrottle`, ReadIOPS vs provisioned) and CPU.
  They decide whether the result is storage-bound or CPU-bound.
- Use the bundled `opensearch-vector-benchmark` skill to run VectorDBBench.

## 1. Disk-Based 1-bit SQ, 100M x 768d (LAION), OpenSearch 3.3 vs 3.7

Single node, 123.6 GiB RAM, 16 vCPU, 787 GB gp3, FAISS HNSW m=16
ef_construction=200, 12 shards, 0 replicas, k=100, ef_search=200, oversample 2,
warm.

| Version | Max QPS | Serial P95 | Serial P99 | Recall@100 | k-NN load time |
|---|---:|---:|---:|---:|---:|
| 3.3 | 2.84 | 0.913 s | 0.938 s | 0.9494 | 110.6 s |
| 3.7 | 674.86 | 0.0106 s | 0.0339 s | 0.9525 | 7.8 s |

The only material configuration difference was `knn.feature.prefetch.enabled`
(absent on 3.3, true on 3.7).

| Concurrency | 3.3 QPS | 3.3 avg latency | 3.7 QPS | 3.7 avg latency |
|---:|---:|---:|---:|---:|
| 50 | 2.53 | 18.26 s | 409.61 | 0.121 s |
| 80 | 2.44 | 32.10 s | 539.54 | 0.147 s |
| 100 | 2.70 | 36.17 s | 667.27 | 0.149 s |
| 120 | 2.84 | 41.48 s | 674.86 | 0.177 s |

Parameter effects on 3.7: see `quantization-1bit-32x.md` (ef 800 -> 200 at
oversample 2: QPS +79%, recall 0.9617 -> 0.9525; k=10: 780.95 QPS).

## 2. Memory-Optimized Search Scale-Out, Same Index, 3.7

`index.knn.memory_optimized_search=true`, ef_search=100, oversample 2, k=100.

| Topology | Total RAM | Warm QPS @100 | Warm avg @100 | Warm serial avg | CPU peak | Recall@100 |
|---|---:|---:|---:|---:|---:|---:|
| 1 x r8g.4xlarge | 123.6 GiB | 93.79 | 1.062 s | 21.1 ms | 16% | 0.9477 |
| 3 x r8g.2xlarge | 185.0 GiB | 771.35 | 129 ms | 11.4 ms | 85-93% | 0.9478 |

Cold (new nodes after blue/green): 2.96 QPS @100, serial 208.9 ms. `graph_memory_usage`
stayed 0 throughout; mapped buffers equalled the index size (310.2 GiB).
0 query failures, 0 rejections, 0 circuit-breaker trips.

## 3. gp3 IOPS A/B (3 x r8g.2xlarge, 3.7, same index)

Only IOPS changed (4,500 -> 12,000).

| Phase | Metric | 4,500 IOPS | 12,000 IOPS | Ratio |
|---|---|---:|---:|---:|
| Cold | QPS @100 | 2.9551 | 17.5033 | 5.92x |
| Cold | Serial avg / P95 / P99 | 208.9 / 329.3 / 358.2 ms | 79.2 / 269.4 / 280.3 ms | 2.64x / 1.22x / 1.28x |
| Warm (290k queries) | QPS @50 / @80 / @100 | 789.75 / 818.20 / 893.26 | 822.63 / 834.89 / 863.04 | 1.04x / 1.02x / 0.97x |

Cold: IOPS peak utilization 112.9%, throughput 11.8%, CPU 2.9%, 4.35 KB per I/O.
Warm: IOPS 1.5%, CPU peak 92.3%.

## 4. r8g vs oi2, OpenSearch 3.9 vs 3.7 (2026-12, same 100M index)

Single node each; 12 shards, 0 replicas, on-disk 32x, m=16, ef_construction=200,
ef_search=100, k=100, oversample 2. 30 s per concurrency step.

| Configuration | QPS @80 / @100 / @120 | P99 @120 | Serial p50 | Recall@100 |
|---|---|---:|---:|---:|
| r8g.4xlarge 3.9, gp3 4,500 IOPS (warmer re-run) | 166.4 / 221.5 / 305.7 | 0.823 s | 10.6 ms | 0.9369 |
| r8g.4xlarge 3.9, gp3 16,000 IOPS | 753-763 / 749-773 / 759-767 | 0.192-0.198 s | 9.4-9.6 ms | 0.9327-0.9364 |
| oi2.4xlarge 3.9, local NVMe | 747-762 / 756-771 / 761-767 | 0.195-0.235 s | 8.7-9.2 ms | 0.9351-0.9360 |
| r8g.4xlarge 3.7, gp3 16,000 IOPS | 682-716 / 705-721 / 720-728 | 0.205-0.207 s | 9.3-9.5 ms | 0.9356-0.9365 |

- On oi2, `ef_search` 100 vs 200 gave the same recall: the ceiling is set by
  1-bit + oversample.
- Cold first rounds: r8g 3.9 after snapshot restore at 4,500 IOPS: 0.21 QPS @80
  (ReadIOPS only ~640, no throttle: random-read latency, not the IOPS cap); r8g
  3.7 after force merge: 4.52 QPS @120; oi2 after 17 h idle: 171.5 QPS @80.
- Import 100M (same EMR Serverless job): oi2 1 h 56 min; r8g 3.7 at 4,500 IOPS
  ~9 h 35 min. Force merge on r8g 3.7: ~13-16 h, single merge thread re-quantizing.

## 5. Keyword and Hybrid Capacity, Distinct Queries (2026-12)

Index: 41,488,110 documents, Cohere multilingual v3 1024d vectors. Single nodes:
oi2.4xlarge 3.9 (4 shards), r8g.4xlarge 3.9 and 3.7 (8 shards, gp3 16,000 IOPS).
Hybrid = `multi_match` + `knn` (k=10), RRF rank_constant 60.

| Workload | oi2 3.9 | r8g 3.9 | r8g 3.7 | Bottleneck |
|---|---:|---:|---:|---|
| Keyword, 80 repeated terms (peak QPS) | 1,819 | 1,343 | 1,288 | CPU |
| Keyword, distinct | 330 | 275 | 254 | CPU (~91%); r8g disk 187-350 IOPS |
| Hybrid, 80 repeated terms | 621 | 502 | 522 | - |
| Hybrid, distinct | 93.2 | 31.4 | 31.2 | oi2 CPU ~90%; r8g EBS IOPS (~16,290, disk 100%, CPU ~36%) |

- Hybrid disk reads per request were 279 (4 shards) vs 546 (8 shards): about 70
  reads per shard-level query. Normalized to 279 reads, r8g would reach ~58 QPS
  [inferred], so about 1.9x of the 3.0x oi2 advantage came from shard count.
- r8g hybrid warmup took 12-16 minutes in the first round; 2 minutes of warmup
  under-reported by 26-42%.
- Version differences disappear when EBS is the limit (31.4 vs 31.2).

## 6. FP16 + Memory-Optimized Search, 10M x 768d, 3.5

1 x r8g.4xlarge, `sq` fp16, no force merge.

| mos | ef_search | QPS | P99 | Recall@10 |
|---|---:|---:|---:|---:|
| on | 100 / 200 / 400 | 786.17 / 787.33 / 786.91 | 7.7-7.9 ms | 0.9421 / 0.9433 / 0.9434 |
| off | 100 / 200 | 481.98 / 346.95 | 8.7 / 9.3 ms | 0.9705 / 0.9882 |

`ef_search` had no effect with mos on in this FP16/3.5 combination; do not apply
the result to 1-bit SQ on 3.6+.

## 7. Earlier In-Memory Measurements (version not recorded)

Kept as rough references for FP32 in-memory HNSW. Prices and "recommended"
labels from the original tables were removed because they could not be verified.

| Vectors x dim | Cluster | Shards / replicas | ef_search | QPS | P95 | Recall@100 |
|---|---|---|---:|---:|---:|---:|
| 1M x 1024 | 2 x r7g.xlarge | 2 / 1 | 40 / 100 / 200 | 1,327.56 / 1,145.40 / 931.13 | 8.4 / 9.2 / 10.5 ms | 0.8388 / 0.9143 / 0.9502 |
| 1M x 1536 | 3 x r7g.2xlarge | 3 / 2 | 100 / 200 | 2,356.32 / 2,044.13 | 11.9 / 12.9 ms | 0.9746 / 0.9915 |
| 10M x 768 | 3 x r8g.2xlarge | 3 / 0 | 40 / 100 / 200 | 2,078.03 / 1,741.79 / 1,333.02 | 6.8 / 7.3 / 8.1 ms | 0.8962 / 0.9389 / 0.9699 |
| 10M x 1024 | 3 x r7g.2xlarge | 3 / 0 | 40 / 100 / 200 | 2,788.63 / 2,435.95 / 1,983.60 | 7.9 / 9.0 / 9.7 ms | 0.8082 / 0.8755 / 0.9133 |
| 100M x 768 | 2 x r8g.16xlarge | 17 / 1 | 100 / 200 / 400 | 2,982.79 / 2,246.56 / 1,512.79 | 9.6 / 10.3 / 12.9 ms | 0.9343 / 0.9454 / 0.9513 |

The same earlier set reported disk-based 32x at 30-70 QPS on 5 x r8g.xlarge.
That result predates prefetch and must not be used for 3.6+ sizing.

GPU-accelerated index build (100M x 768d, 3 x r8g.2xlarge): 56,271 s -> 31,037 s
(1.81x); query performance unaffected.
