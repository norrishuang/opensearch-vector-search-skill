# Guided Capacity-Planning Intake

Use this reference when a user wants cluster sizing, resource estimation, or cost
comparison but has not supplied a complete workload description.

The goal is to make the conversation easy for users who do not know OpenSearch
vector-search terminology. Present choices, accept free-form values, and explain
only the terms needed for the current decision.

## Interaction Pattern

Start with the five-item form below. Adapt it to facts already provided and omit
answered fields. The user may reply with option numbers, labels, custom values, or
"not sure". Do not show the advanced form in the same message unless the user asks
for all parameters or has already supplied most basic inputs.

```text
为了先做一版 OpenSearch 向量集群评估，请告诉我：

1. 向量数量（必填）
   例如：1,000 万；或 500 万文档 × 每篇 3 个向量

2. 向量维度（必填）
   例如：384 / 768 / 1024 / 1536；不知道可填写 embedding 模型名称

3. 环境
   A. 开发/测试
   B. 生产
   C. 不确定

4. 优先目标
   A. 搜索质量和低延迟
   B. 成本
   C. 两者平衡
   D. 请比较多个方案

5. OpenSearch 版本（会改变可选方案）
   A. 3.9 或新建集群
   B. 3.6 - 3.8
   C. 3.5 或更早
   D. 不确定

你只回答前两项也可以；算法、压缩和集群配置可以由我推荐。
```

After the user answers, ask only the advanced inputs that materially distinguish
the candidate configurations. Present this expanded menu when useful:

```text
可选的进一步信息：

1. 搜索方案
   A. HNSW + FAISS（推荐默认，适合大多数近似搜索）
   B. HNSW + Lucene
   C. 精确搜索
   D. 不确定，请推荐

2. 运行模式
   A. 内存模式（1x/2x，低延迟、内存成本高）
   B. 磁盘模式（compression_level 4x-32x，量化码在内存、全精度向量在磁盘，
      需 OpenSearch 3.6+，建议 3.7+）
   C. 两种都比较
   D. 不确定，请推荐

3. 压缩/量化
   A. 不压缩 FP32（质量优先）
   B. FP16 / half_float，2x（half_float 需 3.9）
   C. 4-bit SQ，8x（3.9+，磁盘模式）
   D. 2-bit SQ，16x（3.9+，磁盘模式）
   E. 1-bit SQ，32x（3.6+，成本优先的默认起点，需验证召回率）
   F. half_float + 1-bit，16x（3.9+，磁盘上的全精度副本减半）
   G. 比较多个方案
   H. 不确定，请推荐

4. 性能目标
   峰值 QPS、P95/P99 延迟、top-k、目标 Recall
   查询是否大量重复（热点查询）还是基本不重复
   重启/扩容后的冷启动能容忍多久

5. 可用性与数据增长
   副本数：0 / 1（生产常用）/ 2 / 不确定
   未来 12 个月增长：例如 30%

6. 磁盘数据与 shard/CPU
   非向量字段主分片数据量：例如 200 GiB；或每条文档平均字节数
   目标 primary shard 大小：25-50 GiB，默认 50 GiB
   active shard:vCPU：默认 1:1，可填写自定义比例
   如果已有索引，优先提供实际 pri.store.size；它将直接作为主分片
   总大小，不再额外叠加向量、非向量数据或索引开销系数

7. 部署信息
   AWS Region、OpenSearch 版本、预算或已有实例限制
   成本结果默认给出 3 个不同实例类型，并按月成本从高到低排列
```

Do not expose every choice when a shorter question is enough. For example, if the
user has already selected on-disk 32x, do not ask the generic compression menu
again; ask for version, latency tolerance, and storage performance instead.

## Required and Derived Inputs

The initial minimum is:

- vector count at the planning horizon
- vector dimension

For a production recommendation, also collect or explicitly estimate:

- non-vector primary data size, excluding replicas
- measured `pri.store.size` when available; it overrides component estimates
- target primary shard size, default 50 GiB and normally 25-50 GiB
- active shards per vCPU, default 1
- replica count
- AWS Region for current pricing; without it, cost ranking remains unverified

Help derive them when necessary:

```text
planning_vectors =
  current_items * vectors_per_item * (1 + growth_rate)
```

If vectors are added and deleted over time, ask whether the supplied count means
currently searchable live vectors or cumulative indexed vectors. Use live vectors
for steady-state capacity and discuss merge/indexing headroom separately.

Derive dimension from the embedding model only when the model and selected output
dimension are unambiguous. Otherwise ask the user to confirm it.

## Normalize Ambiguous Terms

Users may use "algorithm" to mean different things. Normalize it into:

- ANN method: HNSW or exact search
- engine: FAISS or Lucene
- similarity metric: cosine, inner product, or L2
- storage mode: in-memory or on-disk
- quantization/compression: FP32, FP16/2x, byte/4x, 4-bit/8x,
  2-bit/16x, or 1-bit/32x
- vector disk compression, which is separate from KNN memory compression

Do not force a similarity choice if the embedding model defines it. Use cosine as
the provisional default only when vectors are normalized or the model recommends
cosine; otherwise state that the metric must match model training.

## Recommendation Defaults

Use defaults as starting points, not hidden decisions:

- ANN: HNSW
- engine: FAISS
- `m`: 16
- replicas: 1 for a production estimate, 0 for a development estimate
- compare these candidates when mode/compression is unknown:
  - quality-first: in-memory FP32 (or FP16 only if it lands on a cheaper
    instance tier; check the FP16 sizing trap in `quantization-techniques.md`)
  - balanced: disk-based 2-bit/4-bit SQ (16x/8x) on 3.9, or `half_float` 16x;
    on 3.6-3.8 use disk-based 32x with a higher `oversample_factor`
  - cost-first: disk-based 1-bit SQ (32x) on 3.6+, preferably 3.7+

Do not recommend disk-based search based only on vector count. QPS per node,
tail latency, cold-start tolerance, recall, page cache vs rescore pool, EBS IOPS,
and OpenSearch version materially affect it.

Version gates (read `version-capabilities-3x.md`):

- < 3.6: no disk-based option; recommend upgrading first if cost matters.
- 3.6-3.8: 1-bit SQ (32x) available; 2-bit/4-bit SQ and `half_float` are not.
- 3.9: all SQ levels, `half_float`, bf16; use `compression_level` instead of `mode`.
- Unknown: present version-dependent options with their minimum version.

For 1-bit SQ/32x read `quantization-1bit-32x.md`.

## Handling Missing Optional Inputs

If the user supplies only count and dimension, do not block. Produce a preliminary
comparison using clearly labeled scenarios:

1. development: 0 replicas
2. production baseline: 1 replica
3. balanced compression: byte/4x
4. cost-first candidate: disk-based 1-bit SQ (32x) when the version is 3.6+ or
   unknown (label it version-dependent)

Assume zero non-vector data only for an explicitly labeled vector-only lower bound.
Do not present that result as the production estimate.

State that the result is capacity sizing, not a QPS guarantee. Request the following
next because they commonly change node count or architecture:

- peak QPS and concurrency
- P95/P99 latency target
- `k` and recall target
- indexing/update rate
- filter selectivity and hybrid-search use
- availability target and AZ topology
- OpenSearch version (gates disk-based, 2/4-bit SQ, and half_float) and Region
- whether queries repeat (hot set) or are mostly distinct, and cold-start tolerance
- non-vector primary data size or average non-vector bytes per document
- target shard size and active-shard-to-vCPU ratio

## Confirmation Before Calculation

Before calculating, summarize normalized values in a compact table:

| Input | Value | Status |
|---|---|---|
| Planning vector count | ... | provided/derived/assumed |
| Dimension | ... | provided/derived |
| Method and engine | ... | selected/recommended |
| Mode and compression | ... | selected/scenario |
| HNSW `m` | ... | selected/default |
| Replicas | ... | selected/scenario |
| Primary non-vector data | ... | provided/estimated/lower-bound assumption |
| Target primary shard size | ... | selected/default 50 GiB |
| Active shards per vCPU | ... | selected/default 1 |
| QPS and latency | ... | provided/unknown |
| Version and Region | ... | provided/unknown |
| Query uniqueness / cold-start tolerance | ... | provided/unknown |

Ask for correction only when a required or high-impact interpretation is
ambiguous. Otherwise proceed and keep assumptions visible in the result.

## Example Replies the Agent Must Accept

Minimal:

```text
1 亿条，768 维，其余你推荐，生产环境。
```

Choice-based:

```text
1) 100M
2) 768
3) B（生产）
4) D（比较多个方案）
高级选项：HNSW + FAISS；内存和 on-disk 都比较；压缩选 G；
500 QPS，P95 50ms，top-k 10；1 个副本，年增长 40%；
us-east-1，OpenSearch 3.7。
```

Free-form:

```text
现在有 2000 万商品，每个商品两个向量，预计一年增长 50%。
模型输出 1024 维。延迟最好 30ms 内，不清楚该选什么压缩。
```

Normalize all three into the same capacity-planning workflow.
