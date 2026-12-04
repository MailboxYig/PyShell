import voice_guard as vg

CASES = [
    # label, dpy, davey, pynacl, expected status
    ("good pair",           "2.7.1", "0.1.7", "1.5.0", "ok"),
    ("bad davey 0.2.0",     "2.7.1", "0.2.0", "1.5.0", "silent"),
    ("bad davey 0.3.1",     "2.7.1", "0.3.1", "1.5.0", "silent"),
    ("old dpy 2.5",         "2.5.0", "0.2.0", "1.5.0", "silent"),
    ("two-part versions",   "2.7",   "0.2",   "1.5.0", "silent"),
    ("dpy 1.x unaffected",  "1.7.3", "0.1.4", "1.5.0", "ok"),
    ("dpy 1.x old davey",   "1.7.3", "0.2.0", "1.5.0", "ok"),
    ("davey missing",       "2.7.1", None,    "1.5.0", "warn"),
    ("dpy missing",         None,    "0.1.7", "1.5.0", "warn"),
    ("pynacl missing",      "2.7.1", "0.1.7", None,    "warn"),
    ("garbage version",     "nope",  "0.1.7", "1.5.0", "warn"),
    ("0.1.9 still good",    "2.7.1", "0.1.9", "1.5.0", "ok"),
]

failed = 0
for label, dpy, davey, nacl, want in CASES:
    status, line = vg.assess(dpy, davey, nacl)
    ok = status == want
    failed += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + label + "  -> " + status)
    if not ok or want != "ok":
        print("      " + line)

print("cases: %d  failed: %d" % (len(CASES), failed))
raise SystemExit(1 if failed else 0)