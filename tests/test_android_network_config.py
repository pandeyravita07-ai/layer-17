from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from scripts.configure_android_network import ANDROID_NS, configure_android_network


class TestAndroidNetworkConfig(unittest.TestCase):
    def test_only_localhost_is_allowed_for_cleartext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            android = Path(tmp)
            manifest = android / "app/src/main/AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                f'<manifest xmlns:android="{ANDROID_NS}"><application android:label="Control Center" /></manifest>',
                encoding="utf-8",
            )

            configure_android_network(android)

            manifest_root = ET.parse(manifest).getroot()
            application = manifest_root.find("application")
            assert application is not None
            self.assertEqual(
                application.get(f"{{{ANDROID_NS}}}networkSecurityConfig"),
                "@xml/network_security_config",
            )

            network_config = android / "app/src/main/res/xml/network_security_config.xml"
            root = ET.parse(network_config).getroot()
            base = root.find("base-config")
            self.assertIsNotNone(base)
            self.assertEqual(base.get("cleartextTrafficPermitted"), "false")

            domains = root.findall(".//domain")
            self.assertEqual([domain.text for domain in domains], ["localhost"])
            domain_config = root.find("domain-config")
            self.assertIsNotNone(domain_config)
            self.assertEqual(domain_config.get("cleartextTrafficPermitted"), "true")


if __name__ == "__main__":
    unittest.main()
