"""Packaging tests: verifies wheel builds, installs into a fresh venv, and bundled reference data resolves outside the checkout."""
import os
import sys
import glob
import shutil
import tempfile
import unittest
import subprocess

class TestPackaging(unittest.TestCase):
    """Test wheel build, installation in a virtual environment, and execution from an external cwd."""

    def test_wheel_build_and_install_in_venv(self):
        import importlib.util
        if importlib.util.find_spec("build") is None:
            self.skipTest("The 'build' module is unavailable (install via 'pip install build')")

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        temp_dir = tempfile.mkdtemp(prefix="swivel_test_pkg_")
        try:
            dist_dir = os.path.join(temp_dir, "dist")
            os.makedirs(dist_dir, exist_ok=True)

            # Build wheel
            build_cmd = [
                sys.executable,
                "-m",
                "build",
                "--wheel",
                "--no-isolation",
                "-o",
                dist_dir,
                repo_root,
            ]
            build_res = subprocess.run(build_cmd, capture_output=True, text=True)
            self.assertEqual(build_res.returncode, 0, f"Build wheel failed:\n{build_res.stdout}\n{build_res.stderr}")

            wheels = glob.glob(os.path.join(dist_dir, "*.whl"))
            self.assertTrue(wheels, "No .whl file produced in dist directory")
            wheel_path = wheels[0]
            self.assertIn("swivel_books-0.1.0", os.path.basename(wheel_path))

            # Create fresh venv
            venv_dir = os.path.join(temp_dir, "venv")
            venv_res = subprocess.run([sys.executable, "-m", "venv", venv_dir], capture_output=True, text=True)
            self.assertEqual(venv_res.returncode, 0, f"Creating venv failed:\n{venv_res.stderr}")

            venv_python = (
                os.path.join(venv_dir, "Scripts", "python.exe")
                if sys.platform == "win32"
                else os.path.join(venv_dir, "bin", "python")
            )
            self.assertTrue(os.path.exists(venv_python), f"venv python not found at {venv_python}")

            # Install wheel into fresh venv
            install_cmd = [venv_python, "-m", "pip", "install", "--no-deps", wheel_path]
            install_res = subprocess.run(install_cmd, capture_output=True, text=True)
            self.assertEqual(install_res.returncode, 0, f"Wheel install failed:\n{install_res.stdout}\n{install_res.stderr}")

            # Run assertion from a completely separate working directory
            external_cwd = os.path.join(temp_dir, "external_working_dir")
            os.makedirs(external_cwd, exist_ok=True)

            verify_code = (
                "from src.assistant.books import total_spend, spend_by_vendor\n"
                "spend = total_spend()\n"
                "assert spend == 119660.50, f'Expected total_spend 119660.50, got {spend}'\n"
                "v = spend_by_vendor()\n"
                "assert v.get('Brightline Paper') == 27240.50, f'Brightline: {v.get(\"Brightline Paper\")}'\n"
                "assert v.get('Tidewater Freight') == 37770.00, f'Tidewater: {v.get(\"Tidewater Freight\")}'\n"
                "assert v.get('Pinecrest Utilities') == 54650.00, f'Pinecrest: {v.get(\"Pinecrest Utilities\")}'\n"
                "print('PACKAGING_ASSERTIONS_PASSED')\n"
            )

            run_res = subprocess.run(
                [venv_python, "-c", verify_code],
                cwd=external_cwd,
                capture_output=True,
                text=True,
            )
            self.assertEqual(run_res.returncode, 0, f"Verification failed:\n{run_res.stdout}\n{run_res.stderr}")
            self.assertIn("PACKAGING_ASSERTIONS_PASSED", run_res.stdout)

            # Test entry point executable
            swivel_bin = (
                os.path.join(venv_dir, "Scripts", "swivel.exe")
                if sys.platform == "win32"
                else os.path.join(venv_dir, "bin", "swivel")
            )
            if os.path.exists(swivel_bin):
                ver_res = subprocess.run([swivel_bin, "version"], cwd=external_cwd, capture_output=True, text=True)
                self.assertEqual(ver_res.returncode, 0)
                self.assertIn("Swivel 0.1.0", ver_res.stdout)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

if __name__ == "__main__":
    unittest.main()
