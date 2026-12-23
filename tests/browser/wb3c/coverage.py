"""Write tests, evidence and verdicts of the 3C ledger from the driver logs.

Usage: python coverage.py LOG_FOLDER docs/3c/coverage.csv [LINK_PREFIX]

A log is ``<driver>-<width>.txt``. A row passes when checks that name its ID passed at both
widths and none failed, and its "Clause review" names what those checks exercise. A group row
(``C09``) also needs every child row.

This program matches ID labels. It cannot tell whether every clause of a requirement was
exercised: C26 once passed while its word "group" had no check. A person or an agent must read the
requirement against the check names and write the "Clause review". A review that starts with
``GAP`` keeps the row OPEN, one that starts with ``DIFFERS`` states where the Workbench
deliberately behaves otherwise than the original.
"""

import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

ID = r"(?:C\d\d(?:\.\d+)?|UX-\d\d(?:\.\d+)?|N\d\d)"
HEAD = re.compile(rf"^(PASS|FAIL) ((?:{ID}(?:\s*[,/+&]\s*|\s+and\s+|\s+))+)")
WIDTHS = ("1366", "1920")
# rows whose named requirement is proved by checks that carry another ID as well
ALSO = {"UX-01": r"C01(?:\.\d+)?", "UX-03": r"C03(?:\.\d+)?", "UX-04": r"C19(?:\.\d+)?"}


def main(folder: str, table: str, prefix: str = "logs/browser/") -> int:
    seen = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # id -> (driver, width) -> pass, fail
    for log in sorted(Path(folder).glob("*-*.txt")):
        driver, _, width = log.stem.rpartition("-")
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            head = HEAD.match(line)
            if head:
                for rid in re.findall(ID, head[2]):
                    row = rid.partition(".")[0] if rid.startswith("UX") else rid
                    seen[row][driver, width][head[1] == "FAIL"] += 1
    rows = list(csv.DictReader(open(table, encoding="utf-8-sig", newline="")))
    ids = [r["ID"] for r in rows]
    unknown = sorted(set(seen) - set(ids))
    for r in rows:
        if r["Verdict"] == "EXCLUDED":
            continue
        rid = r["ID"]
        own = {k: list(v) for k, v in seen[rid].items()}
        also = [i for i in ids if rid in ALSO and re.fullmatch(ALSO[rid], i)]
        for other in also:
            for k, v in seen[other].items():
                own.setdefault(k, [0, 0])
                own[k] = [a + b for a, b in zip(own[k], v, strict=True)]
        passed = {w: sum(v[0] for (_, x), v in own.items() if x == w) for w in WIDTHS}
        failed = sum(v[1] for v in own.values())
        r["Test ID"] = "; ".join(f"{d}.mjs ({sum(own.get((d, w), [0])[0] for w in WIDTHS)})"
                                 for d in sorted({d for d, _ in own}))
        r["Evidence path"] = "; ".join(f"{prefix}{d}-{w}.txt" for d, w in sorted(own))
        review = (r.get("Clause review") or "").strip()
        read = bool(review) and not review.startswith("GAP")
        r["Verdict"] = "PASS" if all(passed.values()) and not failed and read else "OPEN"
    by = {r["ID"]: r for r in rows}
    for r in rows:
        kids = [x for x in ids if x.startswith(r["ID"] + ".")]
        if not kids or r["Verdict"] == "EXCLUDED":
            continue
        ok = all(by[k]["Verdict"] == "PASS" for k in kids)
        if not seen[r["ID"]]:
            r["Test ID"] = f"rows {kids[0]} to {kids[-1]}"
            r["Evidence path"] = "; ".join(sorted({p for k in kids for p in
                                                   by[k]["Evidence path"].split("; ") if p}))
            r["Verdict"] = "PASS" if ok and (r.get("Clause review") or "").strip() else "OPEN"
        elif not ok:
            r["Verdict"] = "OPEN"
    with open(table, "w", encoding="utf-8-sig", newline="") as out:
        w = csv.DictWriter(out, rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    still = [r["ID"] for r in rows if r["Verdict"] == "OPEN"]
    print(f"{len(rows)} rows: {sum(r['Verdict'] == 'PASS' for r in rows)} PASS, "
          f"{sum(r['Verdict'] == 'EXCLUDED' for r in rows)} EXCLUDED, {len(still)} OPEN")
    print("OPEN:", " ".join(still) or "none")
    differs = [r["ID"] for r in rows if (r.get("Clause review") or "").startswith("DIFFERS")]
    print("PASS with a stated difference:", " ".join(differs) or "none")
    print("IDs in logs without a row:", " ".join(unknown) or "none")
    return bool(still or unknown)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
