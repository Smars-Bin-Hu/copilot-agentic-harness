import csv
from collections import defaultdict

totals = defaultdict(float)
with open("work/data.csv", newline="") as f:
    for row in csv.DictReader(f):
        totals[row["status"]] += float(row["amount"])

for status, total in sorted(totals.items()):
    print(f"{status}: {total:.2f}")
