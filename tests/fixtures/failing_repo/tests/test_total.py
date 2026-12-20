import unittest
from calculator import total

class TotalTests(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(total(2, 3), 5)
