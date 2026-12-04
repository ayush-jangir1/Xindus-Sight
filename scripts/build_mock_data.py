"""Generate the mock dataset: 22 shipments, their raw partner events and feed sync times.

Every scenario is written in local time relative to a pinned AS_OF clock, so the
output is deterministic. Some shipments are deliberately messy (duplicates, mixed
timezones, a missing timezone, an unknown status code, late-arriving and
out-of-order events) to exercise the timeline builder.

Run:  python scripts/build_mock_data.py
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

AS_OF = datetime(2026, 12, 4, 17, 30, tzinfo=timezone.utc)  # 12:30 ET / 23:00 IST

TZ = {
    "IST": timezone(timedelta(hours=5, minutes=30)),
    "GST": timezone(timedelta(hours=4)),
    "CET": timezone(timedelta(hours=1)),
    "UTC": timezone.utc,
    "ET": timezone(timedelta(hours=-5)),
    "CT": timezone(timedelta(hours=-6)),
    "MT": timezone(timedelta(hours=-7)),
    "PT": timezone(timedelta(hours=-8)),
}


def at(days_ago: int, hhmm: str, tz: str) -> datetime:
    """Local wall-clock time `days_ago` days before AS_OF's local date in `tz`."""
    z = TZ[tz]
    d = AS_OF.astimezone(z).date() - timedelta(days=days_ago)
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, m), tzinfo=z)


@dataclass
class Ev:
    source: str
    code: str
    when: tuple
    location: str
    details: dict = field(default_factory=dict)
    recv_delay_h: float = 0.4
    fmt: str = "local"  # local | utc | naive


# ---------------------------------------------------------------- reference data
SELLERS = {
    "JBP": {"name": "Jaipur Block Prints", "contact": "Ritu Sharma", "city": "Jaipur"},
    "KSC": {"name": "Kerala Spice Co.", "contact": "Anil Menon", "city": "Kochi"},
    "MBW": {"name": "Moradabad Brass Works", "contact": "Imran Qureshi", "city": "Moradabad"},
    "BCS": {"name": "Bengaluru Craft Studio", "contact": "Kavya Rao", "city": "Bengaluru"},
    "CSH": {"name": "Chennai Silk House", "contact": "Lakshmi Iyer", "city": "Chennai"},
    "AYR": {"name": "Ayurveda Roots", "contact": "Neha Joshi", "city": "Mumbai"},
    "PTT": {"name": "Pune Tea Traders", "contact": "Rohan Kulkarni", "city": "Pune"},
    "DLC": {"name": "Delhi Leather Co.", "contact": "Arjun Mehta", "city": "Delhi"},
}

INDIA_BROKER = {
    "DEL": "IndoClear Customs Brokers",
    "BOM": "WestPort Customs Services",
    "MAA": "Coromandel Clearing Agents",
    "BLR": "Deccan Customs Associates",
}

CARRIERS = {
    "UPS": "ups_api",
    "FedEx": "fedex_api",
    "USPS": "usps_api",
    "PacWest Courier": "pacwest_api",
}

DEST_TZ = {"ET": "-05:00", "CT": "-06:00", "MT": "-07:00", "PT": "-08:00"}

# ---------------------------------------------------------------- scenarios
# (id, seller, product, value, consumer(first,last,city,state,tz,phone), origin airport,
#  carrier, tracking, promise_days_from_as_of, scenario note, events, feed_overrides, shuffle)

SCENARIOS: list[dict] = []


def S(**kw):
    SCENARIOS.append(kw)


# --- Healthy ---------------------------------------------------------------
S(id="XS1001", seller="JBP", product="Hand block-printed cotton bedsheet set", value=64,
  consumer=("Emily", "Carter", "Brooklyn", "NY", "ET", "+1-718-555-0142"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827364", promise=-3,
  note="Delivered on time",
  events=[
      Ev("xindus_ops", "BKD", (12, "10:15", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "PKD", (11, "16:40", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "HUB_IN", (10, "09:05", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (10, "14:30", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (9, "11:20", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (8, "02:10", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "ARR", (8, "13:10", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (7, "10:00", "ET"), "New York, US (JFK)"),
      Ev("xindus_ops", "HANDOVER_LM", (7, "17:30", "ET"), "New York, US (JFK)", {"carrier": "UPS", "tracking_number": "1Z9X47A20391827364"}),
      Ev("ups_api", "OR", (7, "21:15", "ET"), "Jamaica, NY", {"desc": "Origin scan"}),
      Ev("ups_api", "IT", (6, "06:40", "ET"), "Secaucus, NJ", {"desc": "Arrived at UPS facility"}),
      Ev("ups_api", "OFD", (6, "08:05", "ET"), "Brooklyn, NY", {"desc": "Out for delivery"}),
      Ev("ups_api", "DL", (6, "14:22", "ET"), "Brooklyn, NY", {"desc": "Delivered: front door"}),
  ])

S(id="XS1002", seller="KSC", product="Assorted whole spices gift box", value=38,
  consumer=("Marcus", "Lee", "Chicago", "IL", "CT", "+1-312-555-0187"),
  gateway="BOM", carrier="USPS", tracking="9400111899223344556677", promise=2,
  note="Delivered early, connection via Dubai",
  events=[
      Ev("xindus_ops", "BKD", (11, "11:00", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "PKD", (10, "15:30", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "HUB_IN", (9, "08:00", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (9, "12:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "LEO", (8, "18:45", "IST"), "Mumbai, IN (BOM)"),
      Ev("airline_api", "DEP", (7, "03:30", "UTC"), "Mumbai, IN (BOM)", {"flight": "MC 220", "from": "BOM", "to": "DXB"}, fmt="utc"),
      Ev("airline_api", "RCF", (7, "10:35", "GST"), "Dubai, AE (DXB)", {"flight": "MC 220"}, fmt="utc"),
      Ev("airline_api", "DEP", (7, "09:15", "UTC"), "Dubai, AE (DXB)", {"flight": "MC 330", "from": "DXB", "to": "ORD"}, fmt="utc"),
      Ev("airline_api", "ARR", (7, "17:20", "CT"), "Chicago, US (ORD)", {"flight": "MC 330"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (6, "11:10", "CT"), "Chicago, US (ORD)"),
      Ev("xindus_ops", "HANDOVER_LM", (6, "18:00", "CT"), "Chicago, US (ORD)", {"carrier": "USPS", "tracking_number": "9400111899223344556677"}),
      Ev("usps_api", "Accepted at USPS Origin Facility", (6, "20:30", "CT"), "Chicago, IL"),
      Ev("usps_api", "Arrived at USPS Regional Facility", (5, "07:10", "CT"), "Palatine, IL"),
      Ev("usps_api", "Out for Delivery", (4, "07:45", "CT"), "Chicago, IL"),
      Ev("usps_api", "Delivered, In/At Mailbox", (4, "13:05", "CT"), "Chicago, IL"),
  ])

S(id="XS1003", seller="MBW", product="Brass table lamp", value=85,
  consumer=("Priya", "Nair", "Dallas", "TX", "CT", "+1-214-555-0119"),
  gateway="DEL", carrier="FedEx", tracking="784512093317", promise=2,
  note="Last-mile scans moving normally",
  events=[
      Ev("xindus_ops", "BKD", (9, "10:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "PKD", (8, "14:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "HUB_IN", (7, "08:30", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (7, "13:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (6, "12:15", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (5, "01:40", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 115", "from": "DEL", "to": "ORD"}, fmt="utc"),
      Ev("airline_api", "ARR", (5, "10:45", "CT"), "Chicago, US (ORD)", {"flight": "MC 115"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (4, "09:30", "CT"), "Chicago, US (ORD)"),
      Ev("xindus_ops", "HANDOVER_LM", (4, "16:00", "CT"), "Chicago, US (ORD)", {"carrier": "FedEx", "tracking_number": "784512093317"}),
      Ev("fedex_api", "PU", (4, "19:20", "CT"), "Chicago, IL", {"desc": "Picked up"}),
      Ev("fedex_api", "AR", (3, "05:10", "CT"), "Memphis, TN", {"desc": "Arrived at FedEx hub"}),
      Ev("fedex_api", "DP", (2, "22:40", "CT"), "Memphis, TN", {"desc": "Departed FedEx hub"}),
      Ev("fedex_api", "AR", (0, "04:50", "CT"), "Dallas, TX", {"desc": "Arrived at FedEx local facility"}),
  ])

S(id="XS1004", seller="BCS", product="Wooden stacking toy set", value=42,
  consumer=("Daniel", "Brooks", "Seattle", "WA", "PT", "+1-206-555-0164"),
  gateway="BLR", carrier="UPS", tracking="1Z9X47A20391827401", promise=10,
  note="Just picked up",
  events=[
      Ev("xindus_ops", "BKD", (1, "11:30", "IST"), "Bengaluru, IN"),
      Ev("xindus_ops", "PKD", (0, "17:45", "IST"), "Bengaluru, IN"),
  ])

S(id="XS1005", seller="CSH", product="Kanchipuram silk saree", value=180,
  consumer=("Sofia", "Martinez", "San Diego", "CA", "PT", "+1-619-555-0133"),
  gateway="MAA", carrier="FedEx", tracking="784512093402", promise=6,
  note="Flight departed (airline + Xindus mirror report, merged)",
  events=[
      Ev("xindus_ops", "BKD", (5, "10:00", "IST"), "Chennai, IN"),
      Ev("xindus_ops", "PKD", (4, "15:20", "IST"), "Chennai, IN"),
      Ev("in_broker_api", "SB_FILED", (3, "11:00", "IST"), "Chennai, IN (MAA)"),
      Ev("in_broker_api", "LEO", (2, "16:30", "IST"), "Chennai, IN (MAA)"),
      Ev("airline_api", "DEP", (0, "06:10", "UTC"), "Chennai, IN (MAA)", {"flight": "MC 455", "from": "MAA", "to": "LAX"}, fmt="utc"),
      Ev("xindus_ops", "FLT_DEP", (0, "11:52", "IST"), "Chennai, IN (MAA)", {"flight": "MC 455"}),
  ])

S(id="XS1006", seller="DLC", product="Leather messenger bag", value=120,
  consumer=("James", "O'Connor", "Boston", "MA", "ET", "+1-617-555-0108"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827422", promise=4,
  note="At US customs, within normal window",
  events=[
      Ev("xindus_ops", "BKD", (5, "12:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "PKD", (4, "15:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "HUB_IN", (4, "20:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (3, "11:30", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (2, "10:00", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (1, "05:30", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "ARR", (1, "16:30", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "ENTRY_FILED", (1, "19:00", "ET"), "New York, US (JFK)"),
  ])

S(id="XS1007", seller="JBP", product="Block-printed cotton kurta set", value=55,
  consumer=("Aisha", "Khan", "Philadelphia", "PA", "ET", "+1-215-555-0176"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827455", promise=1,
  note="Out for delivery today",
  events=[
      Ev("xindus_ops", "BKD", (9, "09:30", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "PKD", (8, "14:10", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "HUB_IN", (7, "09:40", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (7, "15:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (6, "12:30", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (5, "02:00", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "ARR", (5, "13:00", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (4, "10:30", "ET"), "New York, US (JFK)"),
      Ev("xindus_ops", "HANDOVER_LM", (4, "16:45", "ET"), "New York, US (JFK)", {"carrier": "UPS", "tracking_number": "1Z9X47A20391827455"}),
      Ev("ups_api", "OR", (4, "20:10", "ET"), "Jamaica, NY", {"desc": "Origin scan"}),
      Ev("ups_api", "IT", (2, "03:15", "ET"), "Philadelphia, PA", {"desc": "Arrived at UPS facility"}),
      Ev("ups_api", "OFD", (0, "08:10", "ET"), "Philadelphia, PA", {"desc": "Out for delivery"}),
  ])

S(id="XS1008", seller="CSH", product="Silk stole set", value=70,
  consumer=("Ryan", "Mitchell", "Seattle", "WA", "PT", "+1-206-555-0191"),
  gateway="MAA", carrier="FedEx", tracking="784512093488", promise=-5,
  note="Delivered after the promised date",
  events=[
      Ev("xindus_ops", "BKD", (16, "10:00", "IST"), "Chennai, IN"),
      Ev("xindus_ops", "PKD", (15, "16:00", "IST"), "Chennai, IN"),
      Ev("in_broker_api", "SB_FILED", (14, "11:00", "IST"), "Chennai, IN (MAA)"),
      Ev("in_broker_api", "LEO", (11, "15:00", "IST"), "Chennai, IN (MAA)"),
      Ev("airline_api", "DEP", (10, "04:00", "UTC"), "Chennai, IN (MAA)", {"flight": "MC 455", "from": "MAA", "to": "LAX"}, fmt="utc"),
      Ev("airline_api", "ARR", (10, "18:00", "PT"), "Los Angeles, US (LAX)", {"flight": "MC 455"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (8, "11:00", "PT"), "Los Angeles, US (LAX)"),
      Ev("xindus_ops", "HANDOVER_LM", (8, "16:00", "PT"), "Los Angeles, US (LAX)", {"carrier": "FedEx", "tracking_number": "784512093488"}),
      Ev("fedex_api", "PU", (8, "18:30", "PT"), "Los Angeles, CA", {"desc": "Picked up"}),
      Ev("fedex_api", "AR", (6, "09:00", "PT"), "Seattle, WA", {"desc": "Arrived at FedEx local facility"}),
      Ev("fedex_api", "OD", (3, "08:00", "PT"), "Seattle, WA", {"desc": "On FedEx vehicle for delivery"}),
      Ev("fedex_api", "DL", (3, "15:40", "PT"), "Seattle, WA", {"desc": "Delivered: handed to resident"}),
  ])

# --- Problems --------------------------------------------------------------
S(id="XS2001", seller="JBP", product="Indigo block-printed quilt", value=95,
  consumer=("Hannah", "Wright", "Brooklyn", "NY", "ET", "+1-718-555-0125"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827503", promise=3,
  note="Stuck in India export customs: filed 5 days ago, no clearance, no reason given",
  events=[
      Ev("xindus_ops", "BKD", (8, "10:00", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "PKD", (7, "15:00", "IST"), "Jaipur, IN"),
      Ev("xindus_ops", "HUB_IN", (6, "09:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (5, "12:00", "IST"), "Delhi, IN (DEL)"),
  ],
  feeds={"in_broker_api": 2})

S(id="XS2002", seller="KSC", product="Black pepper and cardamom pack", value=30,
  consumer=("Kevin", "Patel", "Edison", "NJ", "ET", "+1-732-555-0150"),
  gateway="BOM", carrier="USPS", tracking="9400111899223344556701", promise=5,
  note="India export customs hold: invoice/HS-code query, seller documents needed",
  events=[
      Ev("xindus_ops", "BKD", (6, "10:30", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "PKD", (5, "14:00", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "HUB_IN", (4, "07:30", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (4, "11:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "QUERY_RAISED", (3, "15:30", "IST"), "Mumbai, IN (BOM)",
         {"reason": "declared invoice value does not match the valuation for HS code 0904 (pepper)",
          "documents_requested": ["corrected commercial invoice", "product specification sheet"]}),
  ])

S(id="XS2003", seller="BCS", product="Hand-painted wooden puzzle set", value=48,
  consumer=("Laura", "Chen", "Portland", "OR", "PT", "+1-503-555-0138"),
  gateway="BLR", carrier="PacWest Courier", tracking="PW-88231047", promise=1,
  note="No carrier scan for 6 days after handover to a regional carrier",
  events=[
      Ev("xindus_ops", "BKD", (14, "11:00", "IST"), "Bengaluru, IN"),
      Ev("xindus_ops", "PKD", (13, "15:00", "IST"), "Bengaluru, IN"),
      Ev("in_broker_api", "SB_FILED", (12, "10:00", "IST"), "Bengaluru, IN (BLR)"),
      Ev("in_broker_api", "LEO", (11, "14:30", "IST"), "Bengaluru, IN (BLR)"),
      Ev("airline_api", "DEP", (9, "03:00", "UTC"), "Bengaluru, IN (BLR)", {"flight": "MC 471", "from": "BLR", "to": "LAX"}, fmt="utc"),
      Ev("airline_api", "ARR", (9, "15:00", "PT"), "Los Angeles, US (LAX)", {"flight": "MC 471"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (7, "10:00", "PT"), "Los Angeles, US (LAX)"),
      Ev("xindus_ops", "HANDOVER_LM", (6, "10:00", "PT"), "Los Angeles, US (LAX)", {"carrier": "PacWest Courier", "tracking_number": "PW-88231047"}),
  ])

S(id="XS2004", seller="DLC", product="Leather laptop sleeve", value=75,
  consumer=("Michael", "Davis", "Atlanta", "GA", "ET", "+1-404-555-0172"),
  gateway="DEL", carrier="USPS", tracking="9400111899223344556718", promise=-2,
  note="No scan for 8 days after USPS acceptance; promised date passed",
  events=[
      Ev("xindus_ops", "BKD", (17, "10:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "PKD", (16, "14:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "HUB_IN", (16, "20:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (15, "11:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (14, "10:30", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (12, "02:00", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "ARR", (12, "13:00", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (10, "11:00", "ET"), "New York, US (JFK)"),
      Ev("xindus_ops", "HANDOVER_LM", (9, "14:00", "ET"), "New York, US (JFK)", {"carrier": "USPS", "tracking_number": "9400111899223344556718"}),
      Ev("usps_api", "Accepted at USPS Origin Facility", (8, "18:00", "ET"), "Jamaica, NY"),
  ])

S(id="XS2005", seller="MBW", product="Brass diya set", value=60,
  consumer=("Olivia", "Brown", "Jersey City", "NJ", "ET", "+1-201-555-0144"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827577", promise=3,
  note="Missed connection in Dubai, rebooked onto a later flight",
  events=[
      Ev("xindus_ops", "BKD", (6, "10:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "PKD", (5, "13:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "HUB_IN", (4, "08:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (4, "12:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (3, "14:00", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (2, "03:00", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 240", "from": "DEL", "to": "DXB"}, fmt="utc"),
      Ev("airline_api", "RCF", (2, "10:40", "GST"), "Dubai, AE (DXB)", {"flight": "MC 240"}, fmt="utc"),
      Ev("airline_api", "OFLD", (2, "18:30", "GST"), "Dubai, AE (DXB)",
         {"flight": "MC 330", "reason": "offloaded from connecting flight MC 330 (DXB-JFK) due to lack of space"}, fmt="utc"),
      Ev("airline_api", "RBK", (1, "09:00", "UTC"), "Dubai, AE (DXB)",
         {"flight": "MC 332", "from": "DXB", "to": "JFK", "scheduled_departure": "2026-12-05T08:00:00+04:00"}, fmt="utc"),
  ])

S(id="XS2006", seller="PTT", product="Darjeeling tea sampler", value=35,
  consumer=("Ethan", "Wilson", "Milwaukee", "WI", "CT", "+1-414-555-0129"),
  gateway="BOM", carrier="FedEx", tracking="784512093555", promise=2,
  note="Missed connection in Frankfurt, no rebooking information",
  events=[
      Ev("xindus_ops", "BKD", (8, "10:00", "IST"), "Pune, IN"),
      Ev("xindus_ops", "PKD", (7, "15:30", "IST"), "Pune, IN"),
      Ev("xindus_ops", "HUB_IN", (6, "09:00", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (6, "13:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "LEO", (5, "11:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("airline_api", "DEP", (3, "01:30", "UTC"), "Mumbai, IN (BOM)", {"flight": "MC 260", "from": "BOM", "to": "FRA"}, fmt="utc"),
      Ev("airline_api", "RCF", (3, "07:10", "CET"), "Frankfurt, DE (FRA)", {"flight": "MC 260"}, fmt="utc"),
      Ev("airline_api", "OFLD", (3, "13:00", "CET"), "Frankfurt, DE (FRA)",
         {"flight": "MC 610", "reason": "connection missed: inbound flight arrived late"}, fmt="utc"),
  ])

S(id="XS2007", seller="MBW", product="Brass wall plate set", value=140,
  consumer=("Grace", "Kim", "Stamford", "CT", "ET", "+1-203-555-0161"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827599", promise=2,
  note="US customs hold: duty pending (DDP, seller pays)",
  events=[
      Ev("xindus_ops", "BKD", (9, "10:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "PKD", (8, "14:00", "IST"), "Moradabad, IN"),
      Ev("xindus_ops", "HUB_IN", (7, "09:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (7, "13:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (6, "11:00", "IST"), "Delhi, IN (DEL)"),
      Ev("airline_api", "DEP", (4, "03:30", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "ARR", (4, "14:00", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "ENTRY_FILED", (4, "18:00", "ET"), "New York, US (JFK)"),
      Ev("us_broker_api", "CBP_HOLD_DUTY", (3, "10:15", "ET"), "New York, US (JFK)",
         {"reason": "duty and fees pending payment", "amount_usd": 38.40, "payer": "seller (DDP)"}),
  ])

S(id="XS2008", seller="AYR", product="Ashwagandha and triphala supplement pack", value=45,
  consumer=("Noah", "Garcia", "Phoenix", "AZ", "MT", "+1-602-555-0183"),
  gateway="BOM", carrier="FedEx", tracking="784512093611", promise=3,
  note="US customs hold: documents required (FDA review)",
  events=[
      Ev("xindus_ops", "BKD", (8, "11:00", "IST"), "Mumbai, IN"),
      Ev("xindus_ops", "PKD", (7, "16:00", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (6, "12:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "LEO", (5, "15:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("airline_api", "DEP", (4, "01:00", "UTC"), "Mumbai, IN (BOM)", {"flight": "MC 480", "from": "BOM", "to": "LAX"}, fmt="utc"),
      Ev("airline_api", "ARR", (4, "15:00", "PT"), "Los Angeles, US (LAX)", {"flight": "MC 480"}, fmt="utc"),
      Ev("us_broker_api", "ENTRY_FILED", (4, "18:00", "PT"), "Los Angeles, US (LAX)"),
      Ev("us_broker_api", "CBP_HOLD_DOCS", (3, "11:30", "PT"), "Los Angeles, US (LAX)",
         {"reason": "FDA review of herbal supplements: documents required",
          "documents_requested": ["FDA Prior Notice confirmation number", "ingredient list and product labels"]}),
  ])

S(id="XS2009", seller="BCS", product="Wooden toy train", value=52,
  consumer=("Chloe", "Adams", "Denver", "CO", "MT", "+1-303-555-0157"),
  gateway="BLR", carrier="FedEx", tracking="784512093644", promise=-1,
  note="Contradictory: FedEx says delivered, then a later hub scan",
  events=[
      Ev("xindus_ops", "BKD", (12, "10:00", "IST"), "Bengaluru, IN"),
      Ev("xindus_ops", "PKD", (11, "15:00", "IST"), "Bengaluru, IN"),
      Ev("in_broker_api", "SB_FILED", (10, "11:00", "IST"), "Bengaluru, IN (BLR)"),
      Ev("in_broker_api", "LEO", (9, "16:00", "IST"), "Bengaluru, IN (BLR)"),
      Ev("airline_api", "DEP", (8, "02:00", "UTC"), "Bengaluru, IN (BLR)", {"flight": "MC 475", "from": "BLR", "to": "ORD"}, fmt="utc"),
      Ev("airline_api", "ARR", (8, "15:00", "CT"), "Chicago, US (ORD)", {"flight": "MC 475"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (7, "10:00", "CT"), "Chicago, US (ORD)"),
      Ev("xindus_ops", "HANDOVER_LM", (6, "09:00", "CT"), "Chicago, US (ORD)", {"carrier": "FedEx", "tracking_number": "784512093644"}),
      Ev("fedex_api", "PU", (6, "12:30", "CT"), "Chicago, IL", {"desc": "Picked up"}),
      Ev("fedex_api", "AR", (5, "03:15", "CT"), "Memphis, TN", {"desc": "Arrived at FedEx hub"}),
      Ev("fedex_api", "OD", (3, "08:00", "MT"), "Denver, CO", {"desc": "On FedEx vehicle for delivery"}),
      Ev("fedex_api", "DL", (3, "13:10", "MT"), "Denver, CO", {"desc": "Delivered: left at front door"}),
      Ev("fedex_api", "AR", (1, "19:40", "CT"), "Memphis, TN", {"desc": "Arrived at FedEx hub"}),
  ])

S(id="XS2010", seller="DLC", product="Leather card wallet set", value=40,
  consumer=("Benjamin", "Scott", "Boston", "MA", "ET", "+1-617-555-0115"),
  gateway="DEL", carrier="UPS", tracking="1Z9X47A20391827620", promise=4,
  note="Missing data: no flight events, but US customs released it",
  events=[
      Ev("xindus_ops", "BKD", (7, "10:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "PKD", (6, "14:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "HUB_IN", (6, "21:00", "IST"), "Delhi, IN"),
      Ev("in_broker_api", "SB_FILED", (5, "11:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (4, "10:00", "IST"), "Delhi, IN (DEL)"),
      Ev("us_broker_api", "ENTRY_FILED", (1, "20:00", "ET"), "New York, US (JFK)"),
      Ev("us_broker_api", "CBP_RELEASED", (0, "06:00", "ET"), "New York, US (JFK)", recv_delay_h=1.0),
  ])

S(id="XS2011", seller="PTT", product="Assam tea gift tin set", value=50,
  consumer=("Mia", "Thompson", "Tucson", "AZ", "MT", "+1-520-555-0198"),
  gateway="BOM", carrier="UPS", tracking="1Z9X47A20391827655", promise=1,
  note="Looks stuck, but the UPS feed hasn't synced for 3 days",
  events=[
      Ev("xindus_ops", "BKD", (13, "10:00", "IST"), "Pune, IN"),
      Ev("xindus_ops", "PKD", (12, "15:00", "IST"), "Pune, IN"),
      Ev("xindus_ops", "HUB_IN", (11, "09:00", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (11, "13:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "LEO", (10, "11:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("airline_api", "DEP", (8, "01:00", "UTC"), "Mumbai, IN (BOM)", {"flight": "MC 480", "from": "BOM", "to": "LAX"}, fmt="utc"),
      Ev("airline_api", "ARR", (8, "15:00", "PT"), "Los Angeles, US (LAX)", {"flight": "MC 480"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (7, "10:00", "PT"), "Los Angeles, US (LAX)"),
      Ev("xindus_ops", "HANDOVER_LM", (6, "15:00", "PT"), "Los Angeles, US (LAX)", {"carrier": "UPS", "tracking_number": "1Z9X47A20391827655"}),
      Ev("ups_api", "OR", (6, "19:00", "PT"), "Los Angeles, CA", {"desc": "Origin scan"}),
      Ev("ups_api", "IT", (4, "06:00", "MT"), "Phoenix, AZ", {"desc": "Arrived at UPS facility"}),
  ],
  feeds={"ups_api": 74})

S(id="XS2012", seller="KSC", product="Masala chai spice kit", value=28,
  consumer=("Lucas", "Rivera", "Houston", "TX", "CT", "+1-713-555-0146"),
  gateway="BOM", carrier="USPS", tracking="9400111899223344556725", promise=0,
  note="Delivery exception: address incomplete, recipient action needed",
  events=[
      Ev("xindus_ops", "BKD", (11, "10:00", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "PKD", (10, "14:00", "IST"), "Kochi, IN"),
      Ev("xindus_ops", "HUB_IN", (9, "08:00", "IST"), "Mumbai, IN"),
      Ev("in_broker_api", "SB_FILED", (9, "12:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("in_broker_api", "LEO", (8, "15:00", "IST"), "Mumbai, IN (BOM)"),
      Ev("airline_api", "DEP", (6, "02:00", "UTC"), "Mumbai, IN (BOM)", {"flight": "MC 290", "from": "BOM", "to": "ORD"}, fmt="utc"),
      Ev("airline_api", "ARR", (6, "13:00", "CT"), "Chicago, US (ORD)", {"flight": "MC 290"}, fmt="utc"),
      Ev("us_broker_api", "CBP_RELEASED", (5, "10:00", "CT"), "Chicago, US (ORD)"),
      Ev("xindus_ops", "HANDOVER_LM", (4, "09:00", "CT"), "Chicago, US (ORD)", {"carrier": "USPS", "tracking_number": "9400111899223344556725"}),
      Ev("usps_api", "Accepted at USPS Origin Facility", (4, "13:00", "CT"), "Chicago, IL"),
      Ev("usps_api", "Arrived at USPS Regional Facility", (2, "22:00", "CT"), "Houston, TX"),
      Ev("usps_api", "Out for Delivery", (1, "08:00", "CT"), "Houston, TX"),
      Ev("usps_api", "Undeliverable as Addressed - Insufficient Address", (1, "15:30", "CT"), "Houston, TX",
         {"reason": "the apartment or unit number is missing from the address",
          "consumer_action": "share the apartment or unit number for the delivery address"}),
  ])

S(id="XS2013", seller="PTT", product="Green tea assortment", value=32,
  consumer=("Zoe", "Turner", "Austin", "TX", "CT", "+1-512-555-0112"),
  gateway="BOM", carrier="FedEx", tracking="784512093699", promise=8,
  note="Booked 4 days ago, never picked up",
  events=[
      Ev("xindus_ops", "BKD", (4, "10:30", "IST"), "Pune, IN"),
  ])

S(id="XS2014", seller="DLC", product="Leather duffel bag", value=160,
  consumer=("Nathan", "Hughes", "Newark", "NJ", "ET", "+1-973-555-0168"),
  gateway="DEL", carrier="FedEx", tracking="784512093722", promise=3,
  note="Healthy but messy: duplicates, mixed timezones, unmapped code, conflicting mirror, late events",
  shuffle=True,
  events=[
      Ev("xindus_ops", "BKD", (6, "10:00", "IST"), "Delhi, IN", fmt="naive"),
      Ev("xindus_ops", "PKD", (5, "14:00", "IST"), "Delhi, IN"),
      Ev("xindus_ops", "Shipment picked up", (5, "14:10", "IST"), "Delhi, IN", recv_delay_h=3),
      Ev("xindus_ops", "HUB_IN", (5, "19:30", "IST"), "Delhi, IN", recv_delay_h=30),
      Ev("in_broker_api", "SB_FILED", (4, "11:00", "IST"), "Delhi, IN (DEL)"),
      Ev("in_broker_api", "LEO", (3, "09:00", "IST"), "Delhi, IN (DEL)"),
      Ev("xindus_ops", "EXP_CLR", (3, "09:05", "IST"), "Delhi, IN (DEL)", fmt="utc"),
      Ev("airline_api", "DEP", (2, "01:00", "UTC"), "Delhi, IN (DEL)", {"flight": "MC 101", "from": "DEL", "to": "JFK"}, fmt="utc"),
      Ev("airline_api", "STATUS_77", (2, "01:05", "UTC"), "Delhi, IN (DEL)", fmt="utc"),
      Ev("xindus_ops", "FLT_DEP", (2, "08:30", "IST"), "Delhi, IN (DEL)", {"flight": "MC 101"}),
      Ev("airline_api", "ARR", (2, "12:30", "ET"), "New York, US (JFK)", {"flight": "MC 101"}, fmt="utc"),
      Ev("us_broker_api", "ENTRY_FILED", (2, "15:00", "ET"), "New York, US (JFK)"),
      Ev("us_broker_api", "CBP_RELEASED", (1, "11:00", "ET"), "New York, US (JFK)", recv_delay_h=20),
      Ev("xindus_ops", "HANDOVER_LM", (1, "18:00", "ET"), "New York, US (JFK)", {"carrier": "FedEx", "tracking_number": "784512093722"}),
      Ev("fedex_api", "PU", (1, "21:30", "ET"), "Jamaica, NY", {"desc": "Picked up"}),
      Ev("fedex_api", "AR", (0, "06:40", "ET"), "Newark, NJ", {"desc": "Arrived at FedEx local facility"}),
  ])


# ---------------------------------------------------------------- build
def iso(dt: datetime, fmt: str) -> str:
    if fmt == "utc":
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if fmt == "naive":
        return dt.replace(tzinfo=None).isoformat(sep=" ")
    return dt.isoformat()


def utc_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def build() -> None:
    shipments, events, feeds = [], [], []
    for sc in SCENARIOS:
        sid = sc["id"]
        first, last, city, state, ctz, phone = sc["consumer"]
        seller = SELLERS[sc["seller"]]
        promised = (AS_OF.astimezone(TZ[ctz]).date() + timedelta(days=sc["promise"])).isoformat()
        bkd = next(e for e in sc["events"] if e.code == "BKD")
        shipments.append({
            "shipment_id": sid,
            "scenario": sc["note"],
            "seller": seller,
            "consumer": {
                "first_name": first, "last_name": last, "city": city, "state": state,
                "phone": phone, "email": f"{first.lower()}.{last.lower().replace(chr(39), '')}@example.com",
            },
            "product": sc["product"],
            "declared_value_usd": sc["value"],
            "incoterm": "DDP",
            "booked_at": iso(at(*bkd.when), "local"),
            "promised_delivery_date": promised,
            "destination_tz": DEST_TZ[ctz],
            "origin": f"{seller['city']}, India",
            "destination": f"{city}, {state}, USA",
            "export_gateway": sc["gateway"],
            "last_mile": {"carrier": sc["carrier"], "source": CARRIERS[sc["carrier"]], "tracking_number": sc["tracking"]},
            "partners": {
                "first_mile": "QuickCollect Logistics",
                "xindus_india": f"Xindus India hub",
                "india_broker": INDIA_BROKER[sc["gateway"]],
                "airline": "Meridian Air Cargo",
                "us_broker": "Liberty Entry Services",
                "xindus_us": "Xindus US gateway",
                "last_mile": sc["carrier"],
            },
        })

        evs = []
        for n, e in enumerate(sc["events"], start=1):
            dt = at(*e.when)
            assert dt <= AS_OF, f"{sid} event {e.code} is in the future"
            received = min(dt + timedelta(hours=e.recv_delay_h), AS_OF - timedelta(minutes=1))
            evs.append({
                "event_id": f"ev_{sid}_{n:02d}",
                "shipment_id": sid,
                "source": e.source,
                "raw_code": e.code,
                "event_time": iso(dt, e.fmt),
                "received_at": utc_z(received),
                "location": e.location,
                "details": e.details,
            })
        if sc.get("shuffle"):
            random.Random(14).shuffle(evs)
        events.extend(evs)

        sources = {"xindus_ops", "in_broker_api", "airline_api", "us_broker_api", CARRIERS[sc["carrier"]]}
        overrides = sc.get("feeds", {})
        for src in sorted(sources):
            hours = overrides.get(src, 1)
            feeds.append({"shipment_id": sid, "source": src, "last_synced_at": utc_z(AS_OF - timedelta(hours=hours))})

    DATA.mkdir(exist_ok=True)
    (DATA / "shipments.json").write_text(json.dumps({"as_of": utc_z(AS_OF), "shipments": shipments}, indent=2), encoding="utf-8")
    (DATA / "events.json").write_text(json.dumps(events, indent=2), encoding="utf-8")
    (DATA / "feeds.json").write_text(json.dumps(feeds, indent=2), encoding="utf-8")
    print(f"Wrote {len(shipments)} shipments, {len(events)} events, {len(feeds)} feed records to {DATA}")


if __name__ == "__main__":
    build()
