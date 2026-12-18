from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "analyze_cluster.py"


def load_module():
    if "opensearchpy" not in sys.modules:
        try:
            import opensearchpy  # noqa: F401
        except ImportError:
            stub = types.ModuleType("opensearchpy")
            stub.OpenSearch = object
            stub.RequestsHttpConnection = object
            sys.modules["opensearchpy"] = stub
    spec = importlib.util.spec_from_file_location("analyze_cluster", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def field(**overrides):
    base = {
        "name": "embedding",
        "dimension": 768,
        "data_type": "float",
        "mode": None,
        "compression_level": None,
        "space_type": "cosinesimil",
        "engine": "faiss",
        "method_name": "hnsw",
        "hnsw_m": 16,
        "hnsw_ef_construction": 256,
        "encoder_name": None,
        "encoder_params": None,
    }
    base.update(overrides)
    return base


class AnalyzeClusterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module()

    def recs(self, vf, version, docs=100_000_000, settings=None):
        detail = {
            "index": "idx",
            "settings": settings or {"knn": "true", "number_of_shards": "12"},
            "vector_fields": [vf],
            "stats": {"docs_count": docs},
            "memory_estimates": [],
        }
        out: list = []
        self.module._analyze_index_config(detail, out, version)
        return out

    def test_compression_level_32x_is_one_bit_disk_based(self) -> None:
        profile = self.module.vector_memory_profile(field(compression_level="32x"))
        self.assertEqual(profile["bytes_per_dim"], 1 / 8)
        self.assertTrue(profile["disk_based"])
        self.assertEqual(profile["rescore_bytes_per_dim"], 4)

    def test_half_float_16x_is_one_bit_with_fp16_rescore(self) -> None:
        profile = self.module.vector_memory_profile(
            field(data_type="half_float", compression_level="16x")
        )
        self.assertEqual(profile["bytes_per_dim"], 1 / 8)
        self.assertEqual(profile["rescore_bytes_per_dim"], 2)

    def test_mode_on_disk_without_level_defaults_to_one_bit(self) -> None:
        profile = self.module.vector_memory_profile(field(mode="on_disk"))
        self.assertTrue(profile["one_bit"])
        self.assertTrue(profile["disk_based"])

    def test_sq_fp16_is_in_memory(self) -> None:
        profile = self.module.vector_memory_profile(
            field(encoder_name="sq", encoder_params={"bits": 16, "type": "fp16"})
        )
        self.assertEqual(profile["bytes_per_dim"], 2)
        self.assertFalse(profile["disk_based"])

    def test_disk_based_below_36_is_critical(self) -> None:
        out = self.recs(field(mode="on_disk", compression_level="32x"), (3, 3))
        self.assertTrue(
            any(r["severity"] == "CRITICAL" and r["category"] == "version" for r in out)
        )

    def test_binary_quantization_suggests_sq(self) -> None:
        out = self.recs(
            field(encoder_name="binary", encoder_params={"bits": 2}), (3, 9)
        )
        quant = [r for r in out if r["category"] == "quantization"]
        self.assertTrue(any("Migrate to SQ 2-bit" in r["action"] for r in quant))

    def test_binary_2bit_before_39_explains_gap(self) -> None:
        out = self.recs(
            field(encoder_name="binary", encoder_params={"bits": 2}), (3, 7)
        )
        self.assertTrue(any("only 1 and 16 bits" in r["action"] for r in out))

    def test_mode_deprecated_on_39(self) -> None:
        out = self.recs(field(mode="on_disk", compression_level="32x"), (3, 9))
        self.assertTrue(any(r["category"] == "mapping" for r in out))
        self.assertTrue(any(r["category"] == "monitoring" for r in out))

    def test_uncompressed_large_index_on_old_version_suggests_upgrade(self) -> None:
        out = self.recs(field(), (3, 3))
        quant = [r for r in out if r["category"] == "quantization"]
        self.assertTrue(quant and "Upgrade to OpenSearch 3.7+" in quant[0]["action"])

    def test_l2_is_not_flagged_as_wrong(self) -> None:
        out = self.recs(field(space_type="l2"), (3, 9), docs=1000)
        space = [r for r in out if r["category"] == "space_type"]
        self.assertTrue(space and "Confirm" in space[0]["message"])

    def test_parse_version(self) -> None:
        self.assertEqual(self.module.parse_version("3.9.0"), (3, 9))
        self.assertIsNone(self.module.parse_version(None))


if __name__ == "__main__":
    unittest.main()
