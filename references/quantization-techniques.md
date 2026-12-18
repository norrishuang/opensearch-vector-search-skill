# Vector Quantization in OpenSearch 3.x

Read `version-capabilities-3x.md` for the version boundaries. For the 1-bit/32x
disk-based path read `quantization-1bit-32x.md`, which holds the measured data.

## 1. Two Independent Choices

Keep these separate when talking to users; many sizing errors mix them up:

1. **Encoding of the in-memory search structure**: none, 16-bit, 7-bit (Lucene
   4x), 4-bit, 2-bit, or 1-bit SQ; legacy BQ; PQ; pre-quantized `byte`/`binary`.
2. **Where full-precision vectors live**: in memory (1x/2x) or on disk for
   rescoring (4x and above). Disk-based full-precision vectors are 4 bytes per
   dimension for `float` and 2 bytes for `half_float`.

## 2. Options and When to Use Them

| Option | How to configure | Version | Compression (vector payload) | Use when |
|---|---|---|---|---|
| FP32 in memory | no encoder, 1x | all | 1x | RAM is affordable and QPS per node must be highest |
| FP16 / BF16 in memory | `sq` bits 16 (`type` fp16, or bf16 on 3.9), or 2x | fp16 all 3.x; bf16 3.9 | 2x | Near-lossless and data fits a cheaper instance size. Check the FP16 sizing trap below |
| `half_float` | `data_type: half_float`, 1x | 3.9 | 2x vs float | Same as FP16, stored natively; also halves the disk copy |
| Lucene 7-bit | `compression_level: 4x` | 2.17+ | about 4x | Lucene-engine disk-based search; no radial search |
| 4-bit SQ | `compression_level: 8x` or `sq` bits 4 | **3.9** | 8x | 1-bit recall is insufficient after oversample tuning |
| 2-bit SQ | `compression_level: 16x` or `sq` bits 2 | **3.9** | 16x | Between 1-bit and 4-bit |
| 1-bit SQ | `compression_level: 32x` or `sq` bits 1; `half_float` + 16x | 3.6 (float), 3.9 (half_float) | 32x (float) | Default cost-first choice; RaBitQ-style estimator; uses memory-optimized search |
| Binary quantization (BQ) | `encoder.name: binary`, bits 1/2/4/8 | legacy | 32x-4x | Existing indexes only. Migrate to SQ |
| Byte vectors | `data_type: byte` | all | 4x | The model already emits int8 embeddings |
| Product quantization | trained model, IVF/HNSW `pq` | all | up to 64x | Specialist case; needs training data and a separate validation plan |

Before 3.9, the Faiss `sq` encoder accepted only `bits` 1 and 16. Customers on 2-bit
BQ therefore had no equal SQ level: the move was 2-bit BQ (16x) to 1-bit SQ (32x).
On 3.9 the 2-bit SQ option exists.

## 3. Memory Formula

Official HNSW estimate [docs]:

```text
KNN memory bytes per vector = 1.1 x (dimension x bits_per_dimension / 8 + 8 x m)
Total = per_vector x vectors x (replicas + 1)
```

| Encoding | bits/dim | 768d, m=16 | 1024d, m=16 | Graph-link share (768d) |
|---|---:|---:|---:|---:|
| FP32 | 32 | 3,520.0 B | 4,646.4 B | 4% |
| FP16 / half_float | 16 | 1,830.4 B | 2,393.6 B | 8% |
| Lucene 4x (~8-bit) | 8 | 985.6 B | 1,267.2 B | 14% |
| 4-bit SQ | 4 | 563.2 B | 704.0 B | 25% |
| 2-bit SQ / BQ | 2 | 352.0 B | 422.4 B | 40% |
| 1-bit SQ | 1 | 246.4 B | 281.6 B | 57% |

Implications:

- "32x" applies to the vector payload (3,072 B -> 96 B at 768d), not to total
  memory. 768d FP32 -> 1-bit total memory falls about 14.3x, not 32x.
- Moving 2-bit -> 1-bit at 768d saves 30% of KNN memory, not 50%.
- Higher dimensions make compression more effective: at 1024d, 16x -> 32x cuts a
  15B-vector memory floor from about 5.76 TiB to 3.84 TiB (-33%).
- `m` is a real cost at high compression: m=32 instead of 16 adds 128 B/vector,
  more than the entire 1-bit code at 768d.

The formula sizes the HNSW structure only. On disk-based paths also size the
page cache for the rescore pool (`vectors x dimension x 4` for float, `x 2` for
half_float); see `cost-optimization.md`.

## 4. Recall Levers After Quantization

Apply in this order and measure each step:

1. `oversample_factor` (disk-based): 1 -> 2 raised Recall@100 from 0.9342 to
   0.9617 at `ef_search` 800 on 1-bit SQ.
2. Lower `ef_search` to recover throughput once oversampling restores recall.
3. Larger code on 3.9 (16x, then 8x) or `half_float` 16x if FP16 rescoring is
   acceptable.
4. `m` and `ef_construction` (requires reindex; costs memory and build time).
5. Fall back to in-memory FP16/FP32 only when the above cannot meet the target.

Vector dimension matters: in earlier binary-quantization tests, recall loss was
larger for low-dimensional vectors (128d) than for 768d+ vectors. Treat 1-bit on
< 384 dimensions as high risk until measured.

## 5. Migration Procedure (BQ or FP16 -> SQ)

```text
1. Build a sample index (same data, same queries) for current and target encoding
2. Compare top-k recall, QPS, P95/P99, memory, ReadIOPS after warmup
3. Test radial / min_score recall separately if the application uses it
4. Create the production index with the new mapping; reindex or re-ingest
5. Switch the alias atomically; keep the old index for rollback
```

Compare against the current index, not only the absolute numbers of the new one.
On 3.9 benchmark 32x (oversample 2), 16x, and 8x together so the cheapest
encoding that meets recall can be chosen in one round.

## 6. FP16 Sizing Trap

At 100M x 768d FP16 needs about 170.5 GiB of KNN memory. That does not fit one
r8g.4xlarge (128 GiB) and forced 3 x r8g.4xlarge, whose QPS per dollar (328 per
$1K/month) was below both FP32 on one r8g.16xlarge (520) and 1-bit disk-based on
one r8g.4xlarge (594). Check where the compressed size lands relative to the
instance ladder before recommending FP16 as the "balanced" option. On 3.9
evaluate disk-based 16x/8x SQ as the middle option instead.
