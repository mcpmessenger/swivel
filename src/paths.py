"""Swivel Path Management: Resolves read-only bundled data and working directories."""
import os

def data_root() -> str:
    """Where bundled reference data lives: the repo root in a checkout, the installed package location when installed.
    
    All read-only lookups of fixtures, reconciliation.csv, report.md, and the emblem go through this.
    """
    src_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(src_dir)

    # 1. In a checkout (or if installed at parent level): fixtures/ledger.csv at parent_dir/fixtures/ledger.csv
    if os.path.exists(os.path.join(parent_dir, "fixtures", "ledger.csv")):
        return parent_dir

    # 2. In an installed package where reference data is bundled inside src:
    if os.path.exists(os.path.join(src_dir, "fixtures", "ledger.csv")):
        return src_dir

    # Fallback to parent_dir
    return parent_dir

def work_root() -> str:
    """The current working directory. ALL writable outputs (intake records, traces, run outputs) keep going exactly where they go today."""
    return os.getcwd()

def resolve_data_path(rel_path: str) -> str:
    """Resolves a relative read-only reference data path against data_root() if not existing in current working directory."""
    if not rel_path:
        return rel_path
    if os.path.isabs(rel_path):
        return rel_path
    if os.path.exists(rel_path):
        return os.path.abspath(rel_path)
    
    root = data_root()
    candidate = os.path.join(root, rel_path)
    if os.path.exists(candidate):
        return candidate

    src_dir = os.path.dirname(os.path.abspath(__file__))
    src_cand = os.path.join(src_dir, rel_path)
    if os.path.exists(src_cand):
        return src_cand

    if rel_path.startswith("src/") or rel_path.startswith("src\\"):
        sub_path = rel_path[4:]
        sub_cand = os.path.join(root, sub_path)
        if os.path.exists(sub_cand):
            return sub_cand
        sub_src = os.path.join(src_dir, sub_path)
        if os.path.exists(sub_src):
            return sub_src

    return candidate
