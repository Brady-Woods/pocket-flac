#!/usr/bin/env python3
"""Deepest direct-call stack path from main, from GCC -fcallgraph-info=su files.

Calls through function pointers are not followed, so they are listed: add the
callback's own depth by hand. The ones this firmware uses are printed too:
flac_pull and flac_emit under flac_decode_frame, art_need_bytes under art_decode.
"""
import glob
import re
import sys

frame, calls = {}, {}
for path in glob.glob(sys.argv[1] + "/*.ci"):
    for line in open(path):
        m = re.match(r'node: \{ title: "([^"]+)" label: "([^"]*)"', line)
        if m:
            s = re.search(r"(\d+) bytes \((\w+)", m[2])
            if s:
                frame[m[1]] = int(s[1])
                if s[2] != "static":
                    print("NOT STATIC:", m[1])
        m = re.match(r'edge: \{ sourcename: "([^"]+)" targetname: "([^"]+)"', line)
        if m:
            calls.setdefault(m[1], set()).add(m[2])
if "main" not in frame:
    sys.exit("no main in call graph")

memo = {}


def depth(fn, active):
    if fn in active:
        print("RECURSION:", fn)
        return 0, []
    if fn not in memo:
        best = max((depth(c, active | {fn}) for c in sorted(calls.get(fn, ()))),
                   key=lambda r: r[0], default=(0, []))
        name = fn.split(":")[-1]
        memo[fn] = (frame.get(fn, 0) + best[0], [f"{name}({frame.get(fn, 0)})"] + best[1])
    return memo[fn]


total, path = depth("main", frozenset())
print(f"deepest direct path {total} B:", " > ".join(path))
print("pointer calls from:", ", ".join(sorted(k.split(":")[-1] for k, v in calls.items()
                                              if "__indirect_call" in v)))
for cb in ("flac_pull", "flac_emit", "flac_probe_pull", "flac_skip_bytes", "art_need_bytes"):
    for fn in [f for f in frame if f.split(":")[-1] == cb]:
        d, p = depth(fn, frozenset())
        print(f"callback {d} B:", " > ".join(p))
