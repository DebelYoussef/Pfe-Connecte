"""Build the PDF layer (reportlab + Pillow) for the Lambda python3.12 / x86_64 runtime.

  python infra/build_layer.py        # builds build/pdf-layer.zip and prints its size

deploy.py calls build_layer() only when the requirements changed (or to vendor the packages into the
conventions zip, PDF_BUNDLE_INSTEAD_OF_LAYER). The zip has a top-level python/ folder, the layout that
Lambda adds to the import path.
"""
import hashlib
import pathlib
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
REQUIREMENTS = ROOT / "infra" / "layer" / "requirements-layer.txt"
BUILD = ROOT / "build"
TARGET = BUILD / "python"
ZIP_PATH = BUILD / "pdf-layer.zip"
MAX_ZIP_BYTES = 45 * 1024 * 1024  # Lambda accepts 50 MB zipped in a direct upload

PIP_FLAGS = ["--platform", "manylinux2014_x86_64", "--implementation", "cp",
             "--python-version", "3.12", "--only-binary=:all:", "--upgrade"]

# Removed after the install: tests, caches, docs and data the PDF code never reads.
PRUNE_DIRS = ("__pycache__", "tests", "test", "testing", "docs", "doc", "examples", "samples",
              "demos", "bin")
PRUNE_PATHS = ("reportlab/fonts", "reportlab/graphics/samples", "reportlab/tools",
               "reportlab/docs", "PIL/__pycache__")
PRUNE_SUFFIXES = (".pyc", ".pyi", ".pyx", ".c", ".h", ".md", ".rst", ".txt")


def requirements_hash(path=REQUIREMENTS):
    """SHA-256 of the requirements without comments, blank lines, order or case: a change of text
    that changes no package does not republish the layer."""
    lines = sorted(line.split("#")[0].strip().lower() for line in pathlib.Path(path).read_text().splitlines())
    return hashlib.sha256("\n".join(line for line in lines if line).encode()).hexdigest()


def pip_command(target=TARGET, requirements=REQUIREMENTS):
    return [sys.executable, "-m", "pip", "install", "-r", str(requirements),
            "--target", str(target), *PIP_FLAGS]


def prune(target):
    """Delete what the layer does not need. Returns the number of bytes freed."""
    target = pathlib.Path(target)
    freed = 0

    def remove(path):
        nonlocal freed
        size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() \
            else path.stat().st_size
        freed += size
        shutil.rmtree(path) if path.is_dir() else path.unlink()

    for rel in PRUNE_PATHS:
        if (target / rel).exists():
            remove(target / rel)
    for path in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if not path.exists():
            continue
        if path.is_dir() and (path.name in PRUNE_DIRS or path.name.endswith(".dist-info")):
            remove(path)
        elif path.is_file() and path.suffix in PRUNE_SUFFIXES and path.parent != target:
            remove(path)
    return freed


def zip_directory(target, zip_path):
    """Zip `target` (the python/ folder) with python/ as the top-level folder, in a stable order."""
    target, zip_path = pathlib.Path(target), pathlib.Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(target.rglob("*")):
            if path.is_file():
                zf.write(path, f"python/{path.relative_to(target).as_posix()}")
    return zip_path


def install(target=TARGET):
    """pip install into a clean `target` and prune it. Returns the directory."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    subprocess.run(pip_command(target), check=True)
    prune(target)
    return target


def build_layer(zip_path=ZIP_PATH):
    """Install, prune and zip. Returns the path of the zip (checked against the size limit)."""
    zip_path = zip_directory(install(), zip_path)
    size = zip_path.stat().st_size
    if size > MAX_ZIP_BYTES:
        raise RuntimeError(f"PDF layer is {size / 1e6:.1f} MB zipped (limit {MAX_ZIP_BYTES / 1e6:.0f})")
    return zip_path


if __name__ == "__main__":
    built = build_layer()
    print(f"{built} {built.stat().st_size / 1e6:.1f} MB")
