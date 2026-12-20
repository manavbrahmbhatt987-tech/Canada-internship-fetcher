#!/usr/bin/env python3
"""Unit tests for the internship fetcher's filters.

Run from the repo root:  python3 scripts/test_fetch_postings.py
Uses only the standard library; no network calls (APIs are mocked).
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_postings as fp


class TestCanadaGate(unittest.TestCase):
    def test_province_abbr(self):
        self.assertTrue(fp.is_canada_location("Toronto, ON"))

    def test_province_name(self):
        self.assertTrue(fp.is_canada_location("Montreal, Quebec"))

    def test_country(self):
        self.assertTrue(fp.is_canada_location("Ottawa, Canada"))

    def test_city_bc(self):
        self.assertTrue(fp.is_canada_location("Vancouver, British Columbia, Canada"))

    def test_city_waterloo(self):
        self.assertTrue(fp.is_canada_location("Waterloo, ON"))

    def test_remote_canada(self):
        self.assertTrue(fp.is_canada_location("Remote - Canada"))

    def test_multi_location_with_canada(self):
        # real Astera Labs format: US site listed alongside Canadian site
        self.assertTrue(fp.is_canada_location(
            "San Jose, CA or Toronto, Ontario, Canada"))

    def test_california_rejected(self):
        self.assertFalse(fp.is_canada_location("Long Beach, CA"))

    def test_texas_rejected(self):
        self.assertFalse(fp.is_canada_location("Austin, TX"))

    def test_remote_us_rejected(self):
        self.assertFalse(fp.is_canada_location("Remote - US"))

    def test_bare_remote_rejected(self):
        self.assertFalse(fp.is_canada_location("Remote"))

    def test_empty_rejected(self):
        self.assertFalse(fp.is_canada_location(""))

    def test_london_uk_rejected(self):
        # regression: "London, United Kingdom" must not pass via London, Ontario
        self.assertFalse(fp.is_canada_location("London, United Kingdom"))

    def test_london_uk_abbr_rejected(self):
        self.assertFalse(fp.is_canada_location("London, UK"))

    def test_spelled_out_us_state_rejected(self):
        self.assertFalse(fp.is_canada_location("Richmond, Virginia"))

    def test_ontario_california_rejected(self):
        self.assertFalse(fp.is_canada_location("Ontario, California"))

    def test_london_ontario_still_accepted(self):
        self.assertTrue(fp.is_canada_location("London, ON"))


class TestTitleFilter(unittest.TestCase):
    def test_intern(self):
        self.assertTrue(fp.TITLE_RE.search("Software Engineering Intern"))

    def test_coop(self):
        self.assertTrue(fp.TITLE_RE.search(
            "Embedded Software Engineering Intern (January 2027) (4 month Co-op)"))

    def test_student(self):
        self.assertTrue(fp.TITLE_RE.search("Student Developer"))

    def test_senior_rejected(self):
        self.assertFalse(fp.TITLE_RE.search("Senior Software Engineer"))


class TestSectorGuess(unittest.TestCase):
    def test_firmware(self):
        self.assertEqual(fp.guess_sector("Firmware Engineering Intern"),
                         "Hardware & Embedded")

    def test_software(self):
        self.assertEqual(fp.guess_sector("Software Engineering Intern"),
                         "Software & IT")

    def test_ml(self):
        self.assertEqual(fp.guess_sector("Machine Learning Engineering Intern"),
                         "Data & AI")

    def test_product_design(self):
        self.assertEqual(fp.guess_sector("Product Design Intern"),
                         "Product & Design")


class TestGreenhouseParsing(unittest.TestCase):
    @patch("fetch_postings.get_json")
    def test_filter_pipeline(self, mock_get):
        mock_get.return_value = {"jobs": [
            {"title": "Firmware Intern",
             "location": {"name": "Toronto, ON"},
             "absolute_url": "https://example.com/1"},
            {"title": "Senior Engineer",
             "location": {"name": "Toronto, ON"},
             "absolute_url": "https://example.com/2"},
            {"title": "Software Intern",
             "location": {"name": "Austin, TX"},
             "absolute_url": "https://example.com/3"},
        ]}
        jobs = fp.fetch_greenhouse("fakeboard")
        self.assertEqual(len(jobs), 3)
        kept = [j for j in jobs
                if fp.TITLE_RE.search(j["title"])
                and fp.is_canada_location(j["location"])]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["title"], "Firmware Intern")
        self.assertEqual(kept[0]["url"], "https://example.com/1")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestFroggSource(unittest.TestCase):
    def test_clean_url_strips_tracking(self):
        self.assertEqual(
            fp.clean_url("https://jobs.lever.co/mirego/abc/apply?utm_source=Simplify&ref=Simplify"),
            "https://jobs.lever.co/mirego/abc/apply",
        )

    def test_canada_segment_picks_canada_part(self):
        self.assertEqual(
            fp.canada_segment("New York, NY, USA; Toronto, ON, Canada"),
            "Toronto, ON, Canada",
        )
        self.assertIsNone(fp.canada_segment("New York, NY, USA"))
