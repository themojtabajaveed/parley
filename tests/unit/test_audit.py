from docsdue_voice.ledger.audit import GENESIS, canonical_json


def _fill(audit, n=3):
    return [
        audit.append("s1", "voice", "proposed", f"a{i}", {"i": i, "x": "ہاں"}) for i in range(n)
    ]


def test_chain_grows_and_verifies(audit):
    rows = _fill(audit)
    assert rows[0]["prev_hash"] == GENESIS
    assert rows[1]["prev_hash"] == rows[0]["hash"] and rows[2]["prev_hash"] == rows[1]["hash"]
    assert audit.verify() == {"ok": True, "length": 3, "first_bad_seq": None}


def test_payload_tamper_caught(audit, conn):
    _fill(audit)
    conn.execute("UPDATE audit SET payload_json = '{\"i\":99}' WHERE seq = 2")
    assert audit.verify() == {"ok": False, "length": 2, "first_bad_seq": 2}


def test_prev_hash_tamper_caught(audit, conn):
    _fill(audit)
    conn.execute("UPDATE audit SET prev_hash = ? WHERE seq = 3", (GENESIS,))
    v = audit.verify()
    assert not v["ok"] and v["first_bad_seq"] == 3


def test_canonical_json_stable():
    a = canonical_json({"b": 1, "a": {"y": [1, 2], "x": "हाँ"}})
    b = canonical_json({"a": {"x": "हाँ", "y": [1, 2]}, "b": 1})
    assert a == b == '{"a":{"x":"हाँ","y":[1,2]},"b":1}'
