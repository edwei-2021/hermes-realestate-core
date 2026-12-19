"""X1∕X3 採納模組的 repo 內Smoke（源自外部專家參考套件之測試要點，Ed 12-19 准採納）。

完整 release gate（標註集 precision∕recall、故障注入全表）屬後續立項，
此處守「契約不回退」四件事：
1. crosswalk 衝突直接擋、分數只列建議、源鍵不可變；
2. QualityLedger 重放拒收（同 scan_id 不得灌率）；
3. partial 掃描永不計入 complete；
4. envelope 掃描戳只進 fetched_at、payload 冪等。
"""
from realestate.crosswalk import SourceRecord, decide, suggest_links
from realestate.source_quality import QualityLedger, ScanObservation
from realestate.envelope import to_envelope


def _rec(key, source, **kw):
    return SourceRecord(source_key=key, source=source, **kw)


def test_crosswalk_blocks_conflict_and_never_merges():
    a = _rec("591:1", "591", city="台北市", district="中山區",
             address="中山北路一段1號", property_type="apartment", area_ping=20.0)
    b = _rec("sinyi:9", "sinyi", city="高雄市", district="中山區",
             address="中山路1號", property_type="apartment", area_ping=20.0)
    assert suggest_links([a, b]) == []          # city 衝突直接擋


def test_crosswalk_suggest_needs_two_signals_and_human_decision():
    a = _rec("591:1", "591", city="台北市", district="中山區",
             address="中山路1號", property_type="apartment", area_ping=20.0)
    only_addr = _rec("sinyi:2", "sinyi", city="台北市", district="中山區",
                     address="中山路1號", property_type="apartment")
    same_addr_area = _rec("sinyi:3", "sinyi", city="台北市", district="中山區",
                          address="中山路1號", property_type="apartment", area_ping=20.5)
    assert suggest_links([a, only_addr]) == []  # 僅位址 0.60 < 0.70 不成列
    cands = suggest_links([a, same_addr_area])
    assert len(cands) == 1 and not cands[0].ambiguous
    d = decide(cands[0], accepted=True, decided_by="Ed", reason="覆核識別號一致")
    assert d.accepted and d.model_version == "rules-v1"


def _obs(scan_id, at, *, pages=2, fetched=2, final=True, err=None):
    return ScanObservation(source="591", dataset="sale", scan_id=scan_id,
                           adapter_version="v1", observed_at_s=at,
                           expected_pages=pages, fetched_pages=fetched,
                           coverage_final=final, fetch_error=err,
                           rows_seen=10, valid_rows=10, stable_id_rows=10,
                           coordinate_rows=9, scope_id="tw-taipei")


def test_ledger_rejects_replay_and_partial():
    led = QualityLedger()
    led.add(_obs("R1", 1000))
    try:
        led.add(_obs("R1", 1000))
        assert False, "duplicate scan_id must be rejected"
    except ValueError:
        pass
    led.add(_obs("R2", 2000, pages=3, fetched=2, final=False, err="FetchError:591"))
    s = led.summarize("591", "sale", since_s=0, as_of_s=3000)
    assert s.attempted == 2 and s.completed == 1      # partial 不算 complete
    assert s.complete_rate == 0.5 and "incomplete_coverage" in s.alert_codes


def test_envelope_stamp_never_in_payload():
    std = {"id": "591:20993725", "price": 3000, "observed_last": 999, "lat": 25.0, "lng": 121.5}
    env = to_envelope(std, fetched_at_s=1700000000)
    assert env["key"] == "591:20993725"
    assert env["payload"] == {"id": "591:20993725", "price": 3000}   # C2：戳不落 payload
    assert env["fetched_at"] == 1700000000
