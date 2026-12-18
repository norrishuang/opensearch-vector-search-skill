---
name: vector-search-cost-optimization
description: OpenSearch 3.x vector search sizing and cost optimization guide
---

# OpenSearch Vector Search Sizing and Cost Optimization (3.x)

Read `version-capabilities-3x.md` first. The cheapest valid architecture changed
in OpenSearch 3.6/3.7: disk-based 1-bit SQ went from unusable (2.84 QPS on 3.3) to
the best QPS per dollar in the measured 100M case. Sizing answers that ignore the
version will pick the wrong option.

Evidence labels: **[docs]** official documentation; **[measured]** internal
benchmark in `quantization-1bit-32x.md` or `performance-benchmarks.md`;
**[inferred]** derived, verify before quoting.

## 1. What Drives Cost in 3.x

| Driver | What it costs | Lever | Evidence |
|---|---|---|---|
| KNN memory (HNSW codes + graph) | RAM -> instance size/count | Quantization; `m` | [docs] formula |
| Page cache for the rescore pool (disk-based) | RAM that is not reserved but decides warm vs cold behavior | `half_float` (3.9) halves the pool; more RAM per shard; fewer replicas of cold data | [measured] 8.22x QPS from 1 -> 3 nodes |
| CPU for search | vCPU -> node count; warm disk-based search ends CPU-bound | Replicas/nodes; smaller `k`; lower `ef_search` + oversample | [measured] ~90% CPU at ~760 QPS per r8g.4xlarge |
| Storage capacity | EBS GiB (disk-based keeps full vectors) | `half_float`; target shard size; UltraWarm/warm tiers | [measured] 310.6 GiB store for 100M x 768d |
| Storage IOPS | gp3 provisioned IOPS | Buy for cold-start recovery and to stop throttling; not for warm throughput | [measured] 5.92x cold, ~1.0x warm |
| Shard count | vCPU via the active-shard:vCPU floor; fan-out | Larger target shard size | [measured] 25 -> 50 GB shards cut a 15B plan 48% |
| Replicas | Doubles memory, storage, and shards per replica | Availability decision, not a hidden cost knob | - |

Rule zero: **an optimization lowers cost only if it acts on the binding
constraint.** In a 10B plan, releasing 1,836 GiB of graph memory with
memory-optimized search removed no nodes because CPU bound the cluster; in a 15B
plan, mos cut resident memory 70% and the monthly cost stayed the same because
storage and CPU bound it. Identify the winning constraint before proposing an
optimization.

## 2. Option Selection by Version and Workload

| Situation | Primary candidate | Compare with | Avoid |
|---|---|---|---|
| Any version < 3.6, memory-starved data | Upgrade to 3.7+/3.9 first | In-memory FP32/FP16 while upgrading | Disk-based search (measured 2.84 QPS) |
| 3.6+ cost-sensitive, warm QPS per 16 vCPU below ~700 (k=100) | Disk-based 1-bit SQ (32x), r8g/r7g + gp3 | FP32 in memory on one larger node | Low-bit BQ |
| 3.9, 1-bit recall too low after oversample tuning | Disk-based 2-bit (16x) or 4-bit (8x) SQ | `half_float` 16x | Jumping straight to FP16 in memory |
| 3.9, storage or page cache is the binding constraint | `half_float` + 16x | float 32x | - |
| Very high QPS (> ~2,500 per node class) and strict latency | FP32 in memory | FP16 in memory if it lands on a cheaper instance tier | Disk-based |
| FP16 in memory as "balanced" | Only if the compressed size fits a cheaper instance tier | Disk-based 32x and FP32 | FP16 when it forces more, smaller nodes (100M case: lowest QPS/$) |
| Frequent rebuilds, cold-start sensitive, very large warm data | OI2 (local NVMe; 3.9 writable warm) | r8g + gp3 16k IOPS | Assuming OI2 is faster when warm (it was equal) |
| Write-heavy logs + vectors | Separate vector nodes (r7g/r8g) | OR2 for logs | OR2 for latency-sensitive vectors (10 s min refresh) |

Do not select disk-based search from vector count alone; decide from QPS per node,
tail latency, cold-start tolerance, recall, and version.

## 3. Measured Reference: 100M x 768d (us-east-1, on-demand)

Prices refreshed 2026-12-18 with `scripts/get_opensearch_pricing.py`.

| Option | Deployment | KNN memory | Monthly | Warm QPS | QPS per $1K/month |
|---|---|---:|---:|---:|---:|
| FP32 in memory | 1 x r8g.16xlarge ($4,569.07) | 327.8 GiB | ~$4,580 | ~2,300 (other source) | ~500 |
| FP16 in memory | 3 x r8g.4xlarge ($1,142.45 each) | 170.5 GiB | ~$3,440 | ~800-1,093 (other source) | ~230-320 |
| 1-bit SQ disk-based | 1 x r8g.4xlarge + 1,000 GiB gp3, 16k IOPS | 22.9 GiB | $1,416.45 | 759-767 (3.9, k=100) | ~540 |
| 1-bit SQ disk-based | 1 x oi2.4xlarge | 22.9 GiB | $1,703.64 | 761-767 (3.9, k=100) | ~450 |

The original 2026-08 analysis (older prices, $1,137 for the disk-based node with
default gp3) reported 520 / 328 / 594 QPS per $1K for FP32 / FP16 / 32x. The
ranking is unchanged with current prices and corrected gp3 cost. FP32 and FP16 QPS
were not measured on the same index; label them when citing.

QPS-driven node counts for the same 100M data [inferred from per-node QPS]:

| Peak QPS (k=100, warm) | Disk-based 1-bit SQ on r8g.4xlarge | FP32 in memory |
|---:|---|---|
| <= 700 | 1 node (+1 replica node for HA) | 1 x r8g.16xlarge |
| 1,500 | 2-3 nodes (replicas carry reads) | 1 x r8g.16xlarge |
| 3,000 | 4-5 nodes | 2 x r8g.16xlarge |

Each replica of a disk-based index also needs its own warm page cache, so add
replica nodes before the peak, not during it.

## 4. Storage and IOPS Rules (gp3)

- OpenSearch gp3 free baseline scales with volume size: about 3 IOPS per GiB above
  the base, and 250 MiB/s for a 1,000 GiB volume [measured billing analysis].
  Recompute the free baseline for each volume size before pricing extra IOPS.
- Disk-based cold reads are single-page random reads (about 4.35 KB per I/O) with
  throughput utilization around 12%. Raise IOPS, not throughput.
- Judge IOPS by peak utilization and `IopsThrottle`, not by the average.
- Warm, distinct-query vector search was CPU-bound after removing the throttle.
  Hybrid search (BM25 + k-NN) with distinct queries stayed IOPS-bound on gp3 at
  16,000 IOPS; there, local NVMe (OI2) gave about 3x the QPS (partly from fewer
  shards).
- Budget IOPS for the cold-start target: 12,000 vs 4,500 IOPS shortened the cold
  phase about 6x but did not change warm throughput.

## 5. Large-Scale Lessons (1B-15B vectors)

- **Order**: choose quantization -> memory floor -> shard size -> CPU floor ->
  storage floor -> node count = max of the floors.
- **Shard size is the cheapest lever**: raising the target primary shard from
  25 GB to 50 GB cut a 15B x 1024d (16x) plan from ~$293.6K to ~$153.1K per month
  (-48%) because it removed both shards and the vCPU they required. Weigh recovery
  time per shard, especially with 0 replicas.
- **Lowering CPU:shard saves money only until the memory floor is reached**: 1.5 ->
  1.0 saved 30%; 1.0 -> 0.3 saved only 13% more (memory became the bound).
- **Tiering in one cluster**: hot indexes with mos off, warm indexes with mos on
  freed all warm graph memory (graph_memory_usage = 0). A 10B x 768d plan went from
  $0.45M to $0.22M per year (1-year RI) only after the warm CPU:shard ratio was
  lowered to 0.3:1; at 1:1 the saving was 7%. Mixed hot/warm page-cache contention
  is unmeasured; POC it.
- **UltraWarm offload** of 70% warm data cut the 15B plan to ~$40.2K/month
  (-57%) with slower warm queries. Same-node mos gave no saving in that plan.
- **Circuit breaker**: the k-NN CB is a ceiling, not a reservation; tripping evicts
  graphs LRU. Fully hot, memory-bound plans benefit from a higher CB (50%); tiered
  plans should keep it near 30% to protect page cache.
- **Node count**: keep data nodes at or below about 100, scale in multiples of 3
  across 3 AZs, scale vertically near 100, and keep 3 dedicated masters (M or R
  family; 4xlarge/8xlarge above 100 data nodes). Split clusters by data category,
  not by hot/cold, around 100-150 nodes.
- **Fan-out**: 100M with 12 shards already showed merge overhead (search queue peak
  483). Partition indexes by business dimension when queries target a subset.
- **Same price, different failure domain**: 21 x r8g.16xlarge and 84 x r8g.4xlarge
  cost about the same; with 0 replicas prefer more, smaller nodes.

## 6. Commitment Discounts

Reserved Instances typically reduce instance cost 30-50% (1-year to 3-year).
Apply them to the steady baseline after the architecture is validated; they do
not change which option is cheapest.

## Sizing Formulas (Calculator Model)

### Resource Sizing Order

Do not size a vector cluster from memory alone. Calculate storage/shards, CPU,
KNN memory, and availability independently, then use the largest node-count floor.

### 1. Primary Disk Footprint

Prefer a measured primary-store size. For a new workload, estimate:

```
Primary vector disk GiB =
  vector_count × dimension × bytes_per_dimension
  ÷ vector_disk_compression_ratio ÷ 1024^3

Primary non-vector GiB =
  supplied total
  OR vector_count × average_non_vector_bytes_per_document ÷ 1024^3

Primary index GiB =
  (primary vector disk GiB + primary non-vector GiB)
  × storage_overhead_factor
```

Use 4 bytes per dimension for float32 unless the persisted representation is
known to differ. Memory quantization and disk compression are separate inputs.
For on-disk search, do not divide the full-precision disk copy by the in-memory
compression ratio unless the index format actually compresses that disk copy.

Use `storage_overhead_factor=1.2` as a preliminary default only when measured
primary-store data is unavailable. Avoid double-counting non-vector data if a
provided store size already includes it.

If the user provides measured `pri.store.size`, use it directly as
`primary_index_GiB`. Do not add component estimates or apply the overhead factor
again. The calculator accepts this value through `--primary-index-gib`.

### 2. Shard and CPU Requirement

```
Target primary shard GiB = user value, default 50, normally 25-50
Primary shards = ceil(primary index GiB / target primary shard GiB)
Active shards = primary shards × (replicas + 1)
Required vCPU = ceil(active shards / active_shards_per_vCPU)
```

Default `active_shards_per_vCPU=1`, equivalent to active shard:vCPU = 1:1.
Allow the user to override it. This ratio establishes a CPU floor for shard
execution and does not replace workload benchmarking.

### 3. KNN Memory Requirement

```
KNN memory bytes =
  1.1 × (compressed_vector_bytes_per_record + 8 × HNSW_m)
  × vector_count × (replicas + 1)

Node JVM heap GiB = min(node_memory_GiB × 0.5, 32)
Node KNN available GiB = (node_memory_GiB - JVM_heap_GiB) × 0.75
Nodes by memory = ceil(total_KNN_memory_GiB / node_KNN_available_GiB)
```

The compression ratio applies to the vector payload; HNSW graph links remain
uncompressed in this model.

### 4. Storage and Final Node Count

```
Total provisioned storage GiB =
  primary_index_GiB × (replicas + 1) × storage_headroom_factor

Nodes by CPU = ceil(required_vCPU / instance_vCPU)
Nodes by storage = ceil(total_provisioned_storage_GiB / EBS_GiB_per_node)
Final data nodes =
  max(nodes_by_memory, nodes_by_CPU, nodes_by_storage, HA_minimum_nodes)
```

Use `storage_headroom_factor=1.2` as a starting point for merges and operational
headroom. If the planning vector count does not already include growth, apply
growth before this step.

Report the winning constraint. A result such as "4 nodes required by CPU, 6 by
memory, therefore choose 6" is auditable; "choose 6 nodes" alone is not.

### 5. Three-Option Instance Comparison

Evaluate three different instance types against the same workload inputs. Do not
change compression, replicas, target shard size, or growth assumptions between
rows unless the user explicitly requests an architecture comparison.

Every option must satisfy:

- KNN memory node floor
- active-shard/vCPU node floor
- per-node storage limit
- minimum availability node count

Discard invalid candidates before presenting the result. Sort the three valid
options by estimated monthly total cost from highest to lowest:

| Order | Purpose | Required content |
|---|---|---|
| 1 | Highest cost | Instance type/count, vCPU/RAM, winning constraint, EBS/node, monthly total |
| 2 | Middle cost | Same fields plus why it is the recommended balance or not |
| 3 | Lowest cost | Same fields plus performance and operational tradeoffs |

The labels performance-first, balanced, and cost-first describe tradeoffs; actual
ordering must come from calculated cost. Do not assume that a larger instance is
always more expensive after node count is applied.

Print the normalized workload, shard, replica, compression, storage, and memory
assumptions once before the three options. After the cost-ordered table, add a
separate recommendation:

- If QPS, latency, and recall objectives plus benchmark evidence are available,
  name the recommended option and explain why.
- If performance evidence is unavailable, state that no final performance
  recommendation can be made from capacity and cost alone. Identify the option
  to benchmark first, but do not automatically declare the cheapest option best.

Use current regional prices when the user asks for cost. If prices cannot be
retrieved, show three resource-valid configurations but label cost ranking as
unverified and do not fabricate a high-to-low order.

The calculator accepts exactly three repeatable candidate arguments:

```bash
python3 scripts/estimate_vector_resources.py \
  --vector-count 100000000 \
  --dimension 768 \
  --non-vector-gib 200 \
  --memory-compression 32 \
  --replicas 1 \
  --ha-minimum-nodes 3 \
  --storage-price-per-gib-month 0.122 \
  --candidate r8g.4xlarge:128:16:500:MONTHLY_INSTANCE_PRICE \
  --candidate r8g.2xlarge:64:8:500:MONTHLY_INSTANCE_PRICE \
  --candidate r8g.xlarge:32:4:500:MONTHLY_INSTANCE_PRICE
```

Candidate format:
`INSTANCE_TYPE:MEMORY_GIB:VCPU:EBS_GIB_PER_NODE:MONTHLY_INSTANCE_PRICE`.

### 6. Cost Calculation

```
Monthly Total Cost = Instance Cost + Storage Cost + Data Transfer Cost

Instance Cost = Instance Unit Price × Final Data Node Count
Storage Cost = Total Provisioned EBS GiB × Unit Price + IOPS + Throughput
Data Transfer Cost = Cross-AZ Transfer + Cross-Region Transfer + Internet Outbound
```

Do not multiply instance cost by `(replicas + 1)`. Replica impact is already
included in memory, active shards, storage, and therefore final node count.

Use `scripts/estimate_vector_resources.py` to apply these formulas consistently.


### 7. Disk-Based Additions: QPS Floor and Page Cache

Disk-based search adds two checks that the memory floor does not cover:

```
Nodes by QPS = ceil(peak_QPS / measured_warm_QPS_per_node)   # benchmark-derived

Rescore pool GiB = vector_count × dimension × rescore_bytes_per_dimension
                   × (replicas + 1) ÷ 1024^3
  rescore_bytes_per_dimension = 4 (float) or 2 (half_float, 3.9)

Page cache per node GiB ≈ node_memory - JVM_heap - KNN_memory_per_node
Page cache coverage = (page_cache_per_node × final_nodes) ÷ rescore_pool
```

- Use a measured QPS per node from a warm benchmark with distinct queries. Without
  one, use the 100M x 768d reference (about 700-760 QPS per 16 vCPU, k=100) only as
  a labeled placeholder.
- Coverage below 1 is normal and does not invalidate the design: the measured
  100M clusters ran warm at about 0.25 coverage. It means steady state reads from
  disk for queries outside the hot subset, so budget IOPS, warmup time, and a
  cold-start SLA. Coverage alone does not predict QPS (two single-node runs with
  the same coverage measured 93.79 and 674.86 QPS), so treat it as a risk
  indicator unless the user sets a minimum.
- The calculator supports `--peak-qps`, `--qps-per-node`,
  `--rescore-bytes-per-dimension`, `--min-page-cache-coverage`, and
  `--opensearch-version` for these checks.

## Answer Checklist

- [ ] OpenSearch version stated; disk-based only on 3.6+ (3.7+ preferred)
- [ ] Memory, CPU/shard, storage, QPS, and HA floors shown; winning constraint named
- [ ] Rescore pool and page-cache coverage shown for disk-based options
- [ ] gp3 IOPS sized for cold start and peak, throughput left near baseline
- [ ] Three resource-valid options ordered by current monthly cost
- [ ] Which numbers are measured, documented, or inferred
- [ ] Next validation: warm benchmark with distinct queries, cold-start test,
      recall on production data (radial recall if used)
