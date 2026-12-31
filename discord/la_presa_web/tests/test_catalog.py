import json
import unittest

from catalog import (
    all_device_guides,
    asset_url,
    device_for_guide,
    error_guides,
    extract_data_object,
    guide_url,
)


class CatalogTests(unittest.TestCase):
    def test_extracts_the_same_data_object_used_by_the_web_assistant(self):
        expected = {"ui", "devices", "flows", "branches", "guides"}
        payload = {
            "ui": {},
            "devices": [],
            "flows": {},
            "branches": {},
            "guides": {},
        }
        source = "const DATA = " + json.dumps(payload) + ";\n  const LANGS = [];"
        self.assertEqual(set(extract_data_object(source)), expected)

    def test_device_prefixes(self):
        self.assertEqual(device_for_guide("3DS-Luma.html", {}), "3ds")
        self.assertEqual(device_for_guide("SW-DBI.html", {}), "switch")
        self.assertEqual(device_for_guide("WiiMini-Hack.html", {}), "wii-mini")
        self.assertEqual(device_for_guide("WiiU-Hack.html", {}), "wiiu")
        self.assertEqual(device_for_guide("vWII-Hack.html", {}), "vwii")
        self.assertEqual(device_for_guide("NDS-Twlmenu.html", {}), "ndsi")
        self.assertEqual(device_for_guide("SD-H2testw.html", {}), "sd")

    def test_device_catalog_and_error_filter(self):
        data = {
            "guides": {
                "3DS-Luma-Error-ARM9.html": {"title": {"es": "Error ARM9"}, "desc": {"es": "Error de Luma"}},
                "3DS-Luma.html": {"title": {"es": "Luma"}, "desc": {"es": "Instalación"}},
                "SW-DBI.html": {"title": {"es": "DBI"}, "desc": {"es": "Herramienta"}},
            }
        }
        self.assertEqual(len(all_device_guides(data, "3ds", "es")), 2)
        errors = error_guides(data, "3ds", "es")
        self.assertEqual(len(errors), 1)
        self.assertIn("ARM9", errors[0]["file"])

    def test_public_urls_encode_spaces(self):
        self.assertTrue(guide_url("Wii-Convertidor múltiple.html").endswith("Wii-Convertidor%20m%C3%BAltiple.html"))
        self.assertTrue(asset_url("img/Logo 3DS.png").endswith("img/Logo%203DS.png"))


if __name__ == "__main__":
    unittest.main()
