"""Apply a loopback-only Android cleartext policy to the generated Capacitor project."""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", ANDROID_NS)


def configure_android_network(android_project: Path) -> None:
    manifest_path = android_project / "app" / "src" / "main" / "AndroidManifest.xml"
    xml_dir = android_project / "app" / "src" / "main" / "res" / "xml"
    network_config_path = xml_dir / "network_security_config.xml"

    if not manifest_path.is_file():
        raise FileNotFoundError(f"Android manifest not found: {manifest_path}")

    tree = ET.parse(manifest_path)
    root = tree.getroot()
    application = root.find("application")
    if application is None:
        raise ValueError("Android manifest has no application element")

    application.set(f"{{{ANDROID_NS}}}networkSecurityConfig", "@xml/network_security_config")
    ET.indent(tree, space="    ")
    tree.write(manifest_path, encoding="utf-8", xml_declaration=True)

    xml_dir.mkdir(parents=True, exist_ok=True)
    network_config_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="false">localhost</domain>
    </domain-config>
</network-security-config>
""",
        encoding="utf-8",
    )


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/configure_android_network.py <android-project-dir>", file=sys.stderr)
        return 2
    configure_android_network(Path(sys.argv[1]))
    print("Android cleartext access restricted to localhost.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
