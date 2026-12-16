import csv
import unittest


class TestLoad(unittest.TestCase):
    def test_rows(self):
        with open("work/data.csv", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 5)

    def test_amounts_positive(self):
        with open("work/data.csv", newline="") as f:
            for row in csv.DictReader(f):
                self.assertGreater(float(row["amount"]), 0)


if __name__ == "__main__":
    unittest.main()
