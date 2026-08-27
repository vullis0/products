"""反捏造 benchmark 进 CI：离线检查每个 case 的实际结果与期望一致（正样例 PASS、对抗样例被抓）。"""
from benchmark.run import run_check


def test_faithfulness_benchmark_matches_expectations():
    # run_check 返回 0 = 全部 case 的检测结果与 meta.json 的 expect_faithful 一致
    assert run_check() == 0
