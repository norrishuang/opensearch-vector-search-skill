from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "estimate_vector_resources.py"


def load_module():
    spec = importlib.util.spec_from_file_location(
        "estimate_vector_resources", SCRIPT
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class EstimateVectorResourcesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module()

    def parse(self, *args: str):
        return self.module.parser().parse_args(args)

    def test_final_nodes_use_largest_constraint(self) -> None:
        result = self.module.estimate(
            self.parse(
                "--vector-count",
                "10000000",
                "--dimension",
                "768",
                "--non-vector-gib",
                "100",
                "--replicas",
                "1",
                "--instance-memory-gib",
                "64",
                "--instance-vcpu",
                "8",
                "--ebs-gib-per-node",
                "100",
                "--ha-minimum-nodes",
                "3",
            )
        )
        self.assertEqual(result.primary_shards, 4)
        self.assertEqual(result.active_shards, 8)
        self.assertEqual(result.required_vcpu, 8)
        self.assertEqual(result.nodes_by_cpu, 1)
        self.assertEqual(result.nodes_by_storage, 4)
        self.assertEqual(result.final_data_nodes, 4)
        self.assertEqual(result.winning_constraints, ["storage"])

    def test_cpu_can_be_winning_constraint(self) -> None:
        result = self.module.estimate(
            self.parse(
                "--vector-count",
                "1000000",
                "--dimension",
                "384",
                "--vector-disk-gib",
                "400",
                "--storage-overhead-factor",
                "1",
                "--storage-headroom-factor",
                "1",
                "--target-primary-shard-gib",
                "25",
                "--replicas",
                "1",
                "--instance-memory-gib",
                "64",
                "--instance-vcpu",
                "4",
                "--ebs-gib-per-node",
                "1000",
            )
        )
        self.assertEqual(result.active_shards, 32)
        self.assertEqual(result.required_vcpu, 32)
        self.assertEqual(result.nodes_by_cpu, 8)
        self.assertEqual(result.final_data_nodes, 8)
        self.assertEqual(result.winning_constraints, ["cpu"])

    def test_memory_compression_does_not_change_disk_size(self) -> None:
        base = self.module.estimate(
            self.parse("--vector-count", "1000000", "--dimension", "768")
        )
        compressed = self.module.estimate(
            self.parse(
                "--vector-count",
                "1000000",
                "--dimension",
                "768",
                "--memory-compression",
                "4",
            )
        )
        self.assertEqual(
            base.primary_vector_disk_gib, compressed.primary_vector_disk_gib
        )
        self.assertLess(
            compressed.total_knn_memory_gib, base.total_knn_memory_gib
        )

    def test_measured_primary_store_bypasses_overhead_estimate(self) -> None:
        result = self.module.estimate(
            self.parse(
                "--vector-count",
                "1000000",
                "--dimension",
                "768",
                "--non-vector-gib",
                "100",
                "--storage-overhead-factor",
                "2",
                "--primary-index-gib",
                "150",
            )
        )
        self.assertEqual(result.primary_index_gib, 150)
        self.assertEqual(result.primary_index_source, "measured_primary_store")
        self.assertEqual(result.primary_shards, 3)

    def test_json_cli_output(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--vector-count",
                "1000000",
                "--dimension",
                "768",
                "--format",
                "json",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["primary_shards"], 1)
        self.assertIsNone(payload["final_data_nodes"])
        self.assertIn("non-vector data is zero", payload["warnings"][0])

    def test_three_candidates_are_sorted_by_monthly_cost_high_to_low(self) -> None:
        args = self.parse(
            "--vector-count",
            "10000000",
            "--dimension",
            "768",
            "--non-vector-gib",
            "100",
            "--ha-minimum-nodes",
            "3",
            "--storage-price-per-gib-month",
            "0.08",
            "--candidate",
            "large.search:128:16:500:1000",
            "--candidate",
            "medium.search:64:8:500:400",
            "--candidate",
            "small.search:32:4:500:150",
        )
        report = self.module.evaluate_candidates(args)
        options = report["options"]
        self.assertEqual(report["shared_assumptions"]["primary_shards"], 4)
        self.assertIn("do not assume the cheapest", report["recommendation"])
        self.assertEqual(
            [item["instance_type"] for item in options],
            ["large.search", "medium.search", "small.search"],
        )
        self.assertEqual(
            [item["cost_order_high_to_low"] for item in options],
            [1, 2, 3],
        )
        self.assertTrue(
            options[0]["estimated_monthly_total"]
            > options[1]["estimated_monthly_total"]
            > options[2]["estimated_monthly_total"]
        )

    def test_candidate_comparison_requires_three_different_types(self) -> None:
        with self.assertRaisesRegex(ValueError, "exactly three"):
            self.module.evaluate_candidates(
                self.parse(
                    "--vector-count",
                    "1000000",
                    "--dimension",
                    "768",
                    "--candidate",
                    "one.search:32:4:500:100",
                )
            )

    def disk_based_args(self, *extra: str):
        return self.parse(
            "--vector-count",
            "100000000",
            "--dimension",
            "768",
            "--memory-compression",
            "32",
            "--replicas",
            "0",
            "--rescore-bytes-per-dimension",
            "4",
            "--instance-memory-gib",
            "128",
            "--instance-vcpu",
            "16",
            *extra,
        )

    def test_qps_floor_can_win(self) -> None:
        result = self.module.estimate(
            self.disk_based_args(
                "--peak-qps", "2000", "--qps-per-node", "760",
                "--opensearch-version", "3.9",
            )
        )
        self.assertEqual(result.nodes_by_qps, 3)
        self.assertEqual(result.final_data_nodes, 3)
        self.assertEqual(result.winning_constraints, ["qps"])

    def test_qps_inputs_must_be_paired(self) -> None:
        with self.assertRaisesRegex(ValueError, "peak-qps and qps-per-node"):
            self.module.estimate(self.disk_based_args("--peak-qps", "500"))

    def test_rescore_pool_and_page_cache_coverage(self) -> None:
        result = self.module.estimate(
            self.disk_based_args("--opensearch-version", "3.9")
        )
        self.assertAlmostEqual(result.rescore_pool_gib, 286.1, places=1)
        # 128 GiB node: 32 GiB heap, minus 22.95 GiB KNN memory = ~73 GiB cache
        self.assertAlmostEqual(result.page_cache_coverage, 0.255, places=2)
        self.assertTrue(any("page cache covers" in w for w in result.warnings))

    def test_half_float_halves_rescore_pool(self) -> None:
        result = self.module.estimate(
            self.parse(
                "--vector-count", "100000000", "--dimension", "768",
                "--memory-compression", "16", "--bytes-per-dimension", "2",
                "--replicas", "0", "--rescore-bytes-per-dimension", "2",
                "--opensearch-version", "3.8",
            )
        )
        self.assertAlmostEqual(result.rescore_pool_gib, 143.05, places=1)
        # 2 bytes/dim / 16 = 1 bit per dimension: same KNN memory as float 32x
        self.assertAlmostEqual(result.total_knn_memory_gib, 22.95, places=1)
        self.assertTrue(any("half_float" in w for w in result.warnings))

    def test_min_page_cache_coverage_adds_node_floor(self) -> None:
        result = self.module.estimate(
            self.disk_based_args("--min-page-cache-coverage", "1.0")
        )
        # (286.1 + 22.95) / 96 GiB cache per 128 GiB node -> 4 nodes
        self.assertEqual(result.nodes_by_page_cache, 4)
        self.assertEqual(result.final_data_nodes, 4)
        self.assertIn("page_cache", result.winning_constraints)

    def test_version_gate_below_36(self) -> None:
        result = self.module.estimate(
            self.disk_based_args("--opensearch-version", "3.3")
        )
        self.assertTrue(any("below OpenSearch 3.6" in w for w in result.warnings))

    def test_unknown_version_flags_disk_based(self) -> None:
        result = self.module.estimate(self.disk_based_args())
        self.assertTrue(any("version unknown" in w for w in result.warnings))

    def test_in_memory_has_no_version_warning(self) -> None:
        result = self.module.estimate(
            self.parse("--vector-count", "1000000", "--dimension", "768",
                       "--non-vector-gib", "10")
        )
        self.assertFalse(any("version" in w for w in result.warnings))
        self.assertIsNone(result.rescore_pool_gib)


if __name__ == "__main__":
    unittest.main()
