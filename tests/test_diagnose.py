"""Golden diagnosis for every mock shipment (the table in the plan)."""
import pytest

from wismo.diagnose import diagnose

GOLDEN = {
    # id: (status, stage, action_owner, promise, flags that must be present)
    "XS1001": ("DELIVERED", "DELIVERED", "none", "MET", set()),
    "XS1002": ("DELIVERED", "DELIVERED", "none", "MET", set()),
    "XS1003": ("ON_TRACK", "LAST_MILE", "none", "ON_TIME", set()),
    "XS1004": ("ON_TRACK", "ORIGIN_HUB", "none", "ON_TIME", set()),
    "XS1005": ("ON_TRACK", "IN_FLIGHT", "none", "ON_TIME", {"DUPLICATES_MERGED"}),
    "XS1006": ("ON_TRACK", "IMPORT_CUSTOMS", "none", "ON_TIME", set()),
    "XS1007": ("ON_TRACK", "OUT_FOR_DELIVERY", "none", "ON_TIME", set()),
    "XS1008": ("DELIVERED_LATE", "DELIVERED", "none", "MISSED", set()),
    "XS2001": ("STUCK", "EXPORT_CUSTOMS", "partner", "AT_RISK", set()),
    "XS2002": ("HOLD", "EXPORT_CUSTOMS", "seller", "AT_RISK", set()),
    "XS2003": ("STUCK", "LAST_MILE", "partner", "AT_RISK", {"NO_SCAN"}),
    "XS2004": ("STUCK", "LAST_MILE", "partner", "BREACHED", {"NO_SCAN"}),
    "XS2005": ("DELAYED", "IN_FLIGHT", "partner", "AT_RISK", set()),
    "XS2006": ("STUCK", "IN_FLIGHT", "partner", "AT_RISK", set()),
    "XS2007": ("HOLD", "IMPORT_CUSTOMS", "seller", "AT_RISK", set()),
    "XS2008": ("HOLD", "IMPORT_CUSTOMS", "seller", "AT_RISK", set()),
    "XS2009": ("UNCERTAIN", "LAST_MILE", "partner", "UNKNOWN", {"CONTRADICTION"}),
    "XS2010": ("ON_TRACK", "US_GATEWAY", "none", "ON_TIME", {"MISSING_EVENT"}),
    "XS2011": ("DATA_STALE", "LAST_MILE", "partner", "AT_RISK", {"STALE_FEED"}),
    "XS2012": ("EXCEPTION", "LAST_MILE", "consumer", "AT_RISK", set()),
    "XS2013": ("STUCK", "PICKUP", "partner", "AT_RISK", set()),
    "XS2014": ("ON_TRACK", "LAST_MILE", "none", "ON_TIME",
               {"DUPLICATES_MERGED", "CONFLICT_RESOLVED", "UNMAPPED_CODE", "TZ_ASSUMED", "LATE_ARRIVING_EVENT"}),
}


@pytest.mark.parametrize("sid", sorted(GOLDEN))
def test_golden(sid):
    status, stage, owner, promise, flags = GOLDEN[sid]
    d = diagnose(sid)
    assert d.status == status
    assert d.stage == stage
    assert d.action_owner == owner
    assert d.promise.state == promise
    assert flags <= d.flag_codes()


def test_messy_shipment_raises_no_warning():
    d = diagnose("XS2014")
    assert not [f for f in d.flags if f.severity != "info"], "healthy-but-messy shipment must not raise warnings"


def test_stale_feed_is_not_called_stuck():
    d = diagnose("XS2011")
    assert d.status == "DATA_STALE"
    assert "NO_SCAN" not in d.flag_codes()


def test_bottleneck_traces_to_events_and_rule():
    d = diagnose("XS2001")
    b = d.bottleneck
    assert b.rule_id == "R03" and b.evidence == ["ev_XS2001_04"]
    assert b.overdue_hours > 0 and b.holder_name == "IndoClear Customs Brokers"


def test_seller_actions_come_from_partner_data():
    assert "38.40" in diagnose("XS2007").seller_action
    assert "FDA Prior Notice" in diagnose("XS2008").seller_action
    assert "corrected commercial invoice" in diagnose("XS2002").seller_action


def test_every_problem_shipment_has_a_must_disclose_unknown():
    for sid, (status, *_rest) in GOLDEN.items():
        d = diagnose(sid)
        if status in ("STUCK", "HOLD", "EXCEPTION", "UNCERTAIN", "DATA_STALE"):
            assert any(u.must_disclose for u in d.unknowns), sid
