"""Regression and smoke tests for Swivel CLI entrypoints.

Verifies:
- python -m src.cli intake in an unconfigured environment runs without NameError (sys.argv import bug).
- All CLI-reachable subcommands (receipt, demo, assistant, version) execute cleanly without NameError.
- AST audit guarantees no unimported or undefined module-level names across src/.
"""
import os
import sys
import ast
import builtins
import shutil
import tempfile
import unittest
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class TestCLISmoke(unittest.TestCase):
    """Subprocess smoke tests for CLI entrypoints and regression against missing imports."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="swivel_cli_smoke_")
        self.env = os.environ.copy()
        self.env["SWIVEL_HOME"] = self.temp_dir
        # Ensure PYTHONPATH includes repo root so src.cli is discoverable from any directory
        existing_pythonpath = self.env.get("PYTHONPATH", "")
        self.env["PYTHONPATH"] = (
            f"{REPO_ROOT}{os.pathsep}{existing_pythonpath}" if existing_pythonpath else REPO_ROOT
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_intake_cli_no_config_no_name_error(self):
        """Proves python -m src.cli intake in an unconfigured environment runs folder intake with no NameError."""
        out_dir = os.path.join(self.temp_dir, "intake_out")
        cmd = [
            sys.executable,
            "-m",
            "src.cli",
            "intake",
            "--out",
            out_dir,
        ]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected in stderr:\n{proc.stderr}")
        self.assertNotIn("Traceback", proc.stderr, f"Traceback detected in stderr:\n{proc.stderr}")
        self.assertEqual(proc.returncode, 0, f"CLI intake failed with returncode {proc.returncode}:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("Starting Swivel Email Intake", proc.stdout)
        self.assertIn("Total Emails Processed", proc.stdout)

    def test_intake_cli_business_unconfigured_fails_gracefully_with_no_name_error(self):
        """Proves python -m src.cli intake --business in unconfigured env exits through credential path with no NameError."""
        cmd = [
            sys.executable,
            "-m",
            "src.cli",
            "intake",
            "--business",
            "UnconfiguredTestBiz",
        ]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected in stderr:\n{proc.stderr}")
        self.assertIn("Executing live mailbox intake", proc.stdout)

    def test_receipt_cli_smoke(self):
        """Proves python -m src.cli receipt processes receipt image without NameError."""
        out_dir = os.path.join(self.temp_dir, "receipt_out")
        cmd = [
            sys.executable,
            "-m",
            "src.cli",
            "receipt",
            "fixtures/receipts/clean_receipt.png",
            "--out",
            out_dir,
        ]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected in stderr:\n{proc.stderr}")
        self.assertNotIn("Traceback", proc.stderr, f"Traceback detected in stderr:\n{proc.stderr}")
        self.assertEqual(proc.returncode, 0, f"Receipt intake failed:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("Valid Invoices Extracted", proc.stdout)

    def test_demo_cli_smoke(self):
        """Proves python -m src.cli demo --help runs cleanly without NameError."""
        cmd = [sys.executable, "-m", "src.cli", "demo", "--help"]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected:\n{proc.stderr}")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--replay", proc.stdout)
        self.assertIn("--live", proc.stdout)

    def test_assistant_cli_smoke(self):
        """Proves python -m src.cli assistant --help runs cleanly without NameError."""
        cmd = [sys.executable, "-m", "src.cli", "assistant", "--help"]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected:\n{proc.stderr}")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--host HOST", proc.stdout)
        self.assertIn("--port PORT", proc.stdout)

    def test_version_cli_smoke(self):
        """Proves python -m src.cli version runs cleanly without NameError."""
        cmd = [sys.executable, "-m", "src.cli", "version"]
        proc = subprocess.run(cmd, cwd=REPO_ROOT, env=self.env, capture_output=True, text=True)
        self.assertNotIn("NameError", proc.stderr, f"NameError detected:\n{proc.stderr}")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Swivel 0.1.0", proc.stdout)

    def test_audit_all_src_modules_for_undefined_names(self):
        """Audits AST of all files in src/ to guarantee no module references an undefined global/import."""
        builtin_names = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__"}
        src_dir = os.path.join(REPO_ROOT, "src")
        violations = []

        for root, dirs, files in os.walk(src_dir):
            for file in files:
                if not file.endswith(".py"):
                    continue
                filepath = os.path.join(root, file)
                relpath = os.path.relpath(filepath, REPO_ROOT)
                with open(filepath, "r", encoding="utf-8") as f:
                    code = f.read()
                try:
                    tree = ast.parse(code, filename=filepath)
                except SyntaxError as e:
                    violations.append(f"SyntaxError in {relpath}: {e}")
                    continue

                module_names = set(builtin_names)
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            module_names.add(alias.asname or alias.name.split(".")[0])
                    elif isinstance(node, ast.ImportFrom):
                        for alias in node.names:
                            module_names.add(alias.asname or alias.name)
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        module_names.add(node.name)
                    elif isinstance(node, ast.Assign):
                        for target in node.targets:
                            for n in ast.walk(target):
                                if isinstance(n, ast.Name):
                                    module_names.add(n.id)
                    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                        if hasattr(node, "target") and isinstance(node.target, ast.Name):
                            module_names.add(node.target.id)

                class ScopeChecker(ast.NodeVisitor):
                    def __init__(self):
                        self.scopes = [set(module_names)]

                    def visit_FunctionDef(self, node):
                        local_scope = set()
                        for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                            local_scope.add(arg.arg)
                        if node.args.vararg:
                            local_scope.add(node.args.vararg.arg)
                        if node.args.kwarg:
                            local_scope.add(node.args.kwarg.arg)

                        for child in ast.walk(node):
                            if isinstance(child, ast.Assign):
                                for target in child.targets:
                                    for n in ast.walk(target):
                                        if isinstance(n, ast.Name):
                                            local_scope.add(n.id)
                            elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
                                if hasattr(child, "target") and isinstance(child.target, ast.Name):
                                    local_scope.add(child.target.id)
                            elif isinstance(child, (ast.For, ast.AsyncFor)):
                                for n in ast.walk(child.target):
                                    if isinstance(n, ast.Name):
                                        local_scope.add(n.id)
                            elif isinstance(child, ast.ExceptHandler):
                                if child.name:
                                    local_scope.add(child.name)
                            elif isinstance(child, (ast.Import, ast.ImportFrom)):
                                for alias in child.names:
                                    local_scope.add(alias.asname or alias.name.split(".")[0])
                            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                local_scope.add(child.name)
                            elif isinstance(child, ast.comprehension):
                                for n in ast.walk(child.target):
                                    if isinstance(n, ast.Name):
                                        local_scope.add(n.id)
                            elif isinstance(child, ast.With):
                                for item in child.items:
                                    if item.optional_vars:
                                        for n in ast.walk(item.optional_vars):
                                            if isinstance(n, ast.Name):
                                                local_scope.add(n.id)

                        self.scopes.append(local_scope)
                        for child in node.body:
                            self.visit(child)
                        self.scopes.pop()

                    visit_AsyncFunctionDef = visit_FunctionDef

                    def visit_Lambda(self, node):
                        lambda_scope = set()
                        for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                            lambda_scope.add(arg.arg)
                        self.scopes.append(lambda_scope)
                        self.visit(node.body)
                        self.scopes.pop()

                    def visit_Name(self, node):
                        if isinstance(node.ctx, ast.Load):
                            found = any(node.id in s for s in self.scopes)
                            if not found:
                                violations.append(f"{relpath}:{node.lineno} -> Undefined name '{node.id}'")

                ScopeChecker().visit(tree)

        self.assertEqual(violations, [], f"Undefined names detected across src:\n" + "\n".join(violations))


if __name__ == "__main__":
    unittest.main()
