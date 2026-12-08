import pg_parity


def test_diff_ignores_volatile_fields_and_finds_first_difference():
    a = {"x": pg_parity._clean({"rows": [1, 2], "read_at": "t1"}), "y": {"error": "ValueError: a"}}
    b = {"x": pg_parity._clean({"rows": [1, 2], "read_at": "t2"}), "y": {"error": "ValueError: a"}}
    assert pg_parity.diff(a, b) == {"same": ["x", "y"], "different": {}}
    b["x"]["rows"] = [1, 3]
    assert pg_parity.diff(a, b)["different"] == {"x": "$.rows[1]: '2' != '3'"}
    assert "chỉ có ở B" in pg_parity.first_difference({}, {"k": 1})
