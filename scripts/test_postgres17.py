"""Run product tests against a fresh, disposable local PostgreSQL 17 instance."""

import os
import secrets
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


def docker(*args: str, env=None) -> str:
    return subprocess.check_output(["docker", *args], text=True, env=env).strip()


def main() -> int:
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", FILINGSCOPE_SEC_OFFLINE="1")
    project = "fisco-test-" + secrets.token_hex(6)
    compose = ("compose", "-p", project, "-f", "deploy/compose.test.yml")
    try:
        docker(*compose, "up", "-d", "--wait", "--wait-timeout", "60", env=env)
        container = docker(*compose, "ps", "-q", "postgres", env=env)
        env["FISCO_DISPOSABLE_CONTAINER"] = container
        port = int(docker(*compose, "port", "postgres", "5432", env=env).rsplit(":", 1)[1])
        env["FILINGSCOPE_TEST_DATABASE_URL"] = (
            f"postgresql://postgres:{env['POSTGRES_PASSWORD']}@127.0.0.1:{port}/fisco_test"
        )
        env["METADATA_POSTGRES_DSN"] = env["FILINGSCOPE_TEST_DATABASE_URL"]
        print(docker(*compose, "exec", "-T", "postgres", "postgres", "--version", env=env), flush=True)
        with TemporaryDirectory() as folder:
            report = Path(folder) / "results.xml"
            suites = ["tests/test_m13_enterprise_pilot.py", "tests/test_p4_staging_pilot_qualification.py",
                      "tests/test_p4_whole_question_release.py", "tests/test_p4_definitions_and_grader.py",
                      "tests/test_p4_wired_calculations.py"]
            if "--integration-only" in sys.argv:
                suites = ["tests/test_m13_enterprise_pilot.py", "tests/test_phase2_postgres_metadata.py",
                          "tests/test_postgres_hybrid_retrieval.py"]
            if "--browser" in sys.argv:
                suites.extend(["tests/test_m13_browser_journey.py", "tests/test_workspace_browser.py"])
            result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "--tb=short",
                                     f"--junitxml={report}", *suites], env=env)
            if result.returncode:
                return result.returncode
            if ElementTree.parse(report).find(".//skipped") is not None:
                raise RuntimeError("Required staging tests skipped")
            return 0
    finally:
        docker(*compose, "down", "--volumes", "--timeout", "3", env=env)


if __name__ == "__main__":
    raise SystemExit(main())
