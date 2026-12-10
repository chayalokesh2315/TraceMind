import tempfile
import unittest
from pathlib import Path

import yaml

from microrca.auto_instrument import generate_bundle


class AutoInstrumentTests(unittest.TestCase):
    def test_generates_compose_bundle_for_python_node_and_java(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "py").mkdir(); (root / "node").mkdir(); (root / "java").mkdir()
            (root / "py" / "Dockerfile").write_text("FROM python:3.12\nWORKDIR /app\nCOPY . .\nCMD [\"python\", \"app.py\"]\n")
            (root / "py" / "requirements.txt").write_text("flask\n")
            (root / "node" / "Dockerfile").write_text("FROM node:22\nWORKDIR /app\nCOPY . .\nCMD [\"node\", \"app.js\"]\n")
            (root / "node" / "package.json").write_text('{"name":"test"}')
            (root / "java" / "Dockerfile").write_text("FROM eclipse-temurin:21\nCOPY app.jar /app.jar\nCMD [\"java\", \"-jar\", \"/app.jar\"]\n")
            (root / "java" / "pom.xml").write_text("<project></project>")
            (root / "docker-compose.yml").write_text(yaml.safe_dump({"services": {
                "py-api": {"build": {"context": "./py"}},
                "node-api": {"build": {"context": "./node"}},
                "java-api": {"build": {"context": "./java"}},
                "redis": {"image": "redis:7"},
            }}))
            result = generate_bundle(root)
            self.assertEqual({x["language"] for x in result["detected_services"]}, {"python", "nodejs", "java"})
            self.assertEqual(len(result["unsupported_services"]), 1)
            override = yaml.safe_load((root / ".microrca-otel" / "docker-compose.microrca.yml").read_text())
            self.assertIn("microrca-otel-collector", override["services"])
            self.assertIn("OTEL_EXPORTER_OTLP_ENDPOINT", override["services"]["py-api"]["environment"])
            self.assertTrue((root / "py" / ".microrca-otel" / "sitecustomize.py").is_file())
            telemetry_cfg = __import__("json").loads((root / ".microrca-otel" / "telemetry.example.json").read_text())
            self.assertEqual(set(telemetry_cfg["services"]), {"py-api", "node-api", "java-api"})
            self.assertIn("resource_to_telemetry_conversion", (root / ".microrca-otel" / "otel-collector.yaml").read_text())
            self.assertIn("@opentelemetry/auto-instrumentations-node", (root / "node" / ".microrca-otel" / "Dockerfile.node-api").read_text())
            self.assertIn("opentelemetry-javaagent.jar", (root / "java" / ".microrca-otel" / "Dockerfile.java-api").read_text())
            self.assertTrue((root / "py" / "Dockerfile").read_text().startswith("FROM python:3.12"))

    def test_rejects_missing_compose(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                generate_bundle(td)


if __name__ == "__main__":
    unittest.main()
