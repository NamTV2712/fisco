"""Run product tests against a fresh, disposable local PostgreSQL 17 instance."""

import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


def docker(*args: str, env=None) -> str:
    return subprocess.check_output(["docker", *args], text=True, env=env).strip()


def main() -> int:
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", FILINGSCOPE_SEC_OFFLINE="1")
    container = docker("run", "--rm", "-d", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD",
                       "-e", "POSTGRES_DB=fisco_test", "postgres:17-alpine", env=env)
    try:
        for _ in range(60):
            if subprocess.call(["docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                               stdout=subprocess.DEVNULL) == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL failed readiness")
        env["FISCO_DISPOSABLE_CONTAINER"] = container
        port = int(docker("port", container, "5432/tcp").split(":")[-1])
        env["FILINGSCOPE_TEST_DATABASE_URL"] = (
            f"postgresql://postgres:{env['POSTGRES_PASSWORD']}@127.0.0.1:{port}/fisco_test"
        )
        print(docker("exec", container, "postgres", "--version"), flush=True)
        with TemporaryDirectory() as folder:
            report = Path(folder) / "results.xml"
            suites = ["tests/test_m13_enterprise_pilot.py", "tests/test_p4_staging_pilot_qualification.py",
                      "tests/test_p4_whole_question_release.py", "tests/test_p4_definitions_and_grader.py",
                      "tests/test_p4_wired_calculations.py"]
            if "--browser" in sys.argv:
                suites.append("tests/test_m13_browser_journey.py")
            result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "--tb=short",
                                     f"--junitxml={report}", *suites], env=env)
            if result.returncode:
                return result.returncode
            if ElementTree.parse(report).find(".//skipped") is not None:
                raise RuntimeError("Required staging tests skipped")
            return 0
    finally:
        docker("stop", "-t", "3", container)


if __name__ == "__main__":
    raise SystemExit(main())
