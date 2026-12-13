import shutil

from shipready import bench
from shipready.mcp_server import check_code, get_auth_pattern, request_data_access
from shipready.store import Store


def test_check_code_explains_in_plain_english():
    secret = chr(115) + chr(107) + "_live_" + "0000000000"
    out = check_code(f'import sqlite3\nKEY = "{secret}"\n')
    assert "Stripe live key" in out and "To finish" in out


def test_auth_pattern_and_data_request():
    assert "protect(app)" in get_auth_pattern("fastapi")
    msg = request_data_access("invoice-review", "SAP", "orders:read", "show orders", "priya@company.com")
    assert "sent to IT" in msg
    assert Store().q("SELECT kind FROM requests")[0]["kind"] == "data-access"


def test_bench_analyze(tmp_path, sample):
    root = tmp_path / "runs"
    src = sample("invoice_review")
    for agent in ("agent-a", "agent-b"):
        (root / agent).mkdir(parents=True)
        shutil.copytree(src, root / agent / "invoice-review")
    result = bench.analyze(root)
    assert result["agent-a"]["apps"] == 1 and result["agent-a"]["rules"]["SR001"] == 1
    assert (root / "summary.md").exists() and (root / "results.csv").exists()
