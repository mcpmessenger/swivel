import os
import shutil
from setuptools import setup
from setuptools.command.build_py import build_py

class CustomBuildPy(build_py):
    def run(self):
        super().run()
        target_dir = os.path.join(self.build_lib, "src")
        # Copy fixtures directory
        fixtures_dst = os.path.join(target_dir, "fixtures")
        if os.path.exists(fixtures_dst):
            shutil.rmtree(fixtures_dst)
        shutil.copytree("fixtures", fixtures_dst)

        # Copy reference data files
        for fname in ["reconciliation.csv", "report.md", ".env.example"]:
            if os.path.exists(fname):
                shutil.copy2(fname, os.path.join(target_dir, fname))

if __name__ == "__main__":
    setup(cmdclass={"build_py": CustomBuildPy})
