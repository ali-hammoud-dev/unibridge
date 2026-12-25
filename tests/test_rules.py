from django.test import SimpleTestCase

from sync.mappings import CODES, SCALE
from sync.rules import Code, Date, Email, Grade, Name, Phone, RuleError


class RuleTests(SimpleTestCase):
    def test_names(self):
        self.assertEqual(Name().to_b([" Sally ", "Naim"]), ["Sally Naim"])
        self.assertEqual(Name().to_a(["Nour El Hajj"]), ["Nour", "El Hajj"])

    def test_dates(self):
        self.assertEqual(Date().to_b(["5/3/2004"]), ["2004-03-05"])
        self.assertEqual(Date().to_a(["2004-03-05"]), ["05/03/2004"])
        for wrong in ("31/02/2004", "2004-03-05", "03/05/04", "01/01/3000"):
            with self.assertRaises(RuleError):
                Date().to_b([wrong])

    def test_phones(self):
        for text in ("03-123456", "3123456", "+961 3 123456", "00961 3 123 456"):
            self.assertEqual(Phone().to_b([text]), ["+961 3 123456"])
        self.assertEqual(Phone().to_a(["+961 70 123456"]), ["70-123456"])
        self.assertEqual(Phone().to_a(["+961 3 123456"]), ["03-123456"])
        for wrong in ("12345", "abc"):
            with self.assertRaises(RuleError):
                Phone().to_b([wrong])

    def test_every_grade_in_both_directions(self):
        rule = Grade({"scale": SCALE})
        for letter, points in SCALE.items():
            self.assertEqual(rule.to_b([points]), [letter])
            self.assertEqual(rule.to_a([letter]), [points])
        with self.assertRaises(RuleError):
            rule.to_b([3.55])
        with self.assertRaises(RuleError):
            rule.to_a(["Z"])

    def test_codes(self):
        rule = Code({"codes": CODES})
        self.assertEqual(rule.to_b(["cs"]), ["CMPS"])
        self.assertEqual(rule.to_a(["CMPS"]), ["CS"])
        self.assertEqual(rule.to_b(["PHYS"]), ["PHYS"])

    def test_email(self):
        self.assertEqual(Email().to_b([" Ali@X.example "]), ["ali@x.example"])
        with self.assertRaises(RuleError):
            Email().to_b(["not an email"])
