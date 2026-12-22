"""Explain every flagged actor-day: which feature drove it, and was it the actor's OWN history or its PEERS?

Usage:  python diagnose_flags.py analysis/scorecard.json
"""
import json
import sys
from collections import defaultdict


def find(node, key):
    """Return the first value stored under `key`, searching the whole JSON tree."""
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = find(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = find(value, key)
            if found is not None:
                return found
    return None


def fmt(x):
    return "  -  " if x is None else f"{x:5.2f}"


if len(sys.argv) != 2:
    sys.exit(__doc__)
data = json.load(open(sys.argv[1], encoding="utf-8"))
days = find(data, "actor_days")
if not days:
    sys.exit("No 'actor_days' list found in " + sys.argv[1])

flagged = [d for d in days if d.get("severity")]
print(f"{len(days)} actor-days scored or listed, {len(flagged)} flagged\n")

by_actor = defaultdict(list)
for d in flagged:
    by_actor[(d["actor"], d.get("attribution"))].append(d)

peer_driven = own_driven = 0
for (actor, view), rows in sorted(by_actor.items(), key=lambda kv: (-len(kv[1]), kv[0][0])):
    print(f"{actor} [{view}]: {len(rows)} flagged day(s)")
    for d in sorted(rows, key=lambda r: r["date"]):
        name, c = max(d["contributions"].items(), key=lambda kv: kv[1]["score"])
        refs = c.get("references", {})
        own = refs.get("own", {}).get("score")
        peer = refs.get("peer", {}).get("score")
        if (own is None or own < 3) and peer is not None and peer >= 3:
            peer_driven += 1
            tag = "PEER-DRIVEN"
        else:
            own_driven += 1
            tag = ""
        print(f"  {d['date']}  score {d['score']:5.2f} {d['severity']:6s} "
              f"top={name:34s} own={fmt(own)} peer={fmt(peer)} {tag}")
    print()
print(f"Flagged days driven mainly by PEER comparison: {peer_driven}; by own history or other signals: {own_driven}")
