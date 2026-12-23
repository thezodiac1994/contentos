"""Regenerate the Pydantic types in workers/contentos/contracts from the JSON Schemas."""
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[3]
out = root / "workers" / "contentos" / "contracts"
names = sorted(p.name.removesuffix(".schema.json") for p in (root / "packages/contracts/schemas").glob("*.schema.json"))
for name in names:
    subprocess.run(
        [sys.executable, "-m", "datamodel_code_generator",
         "--input", str(root / f"packages/contracts/schemas/{name}.schema.json"),
         "--input-file-type", "jsonschema", "--output-model-type", "pydantic_v2.BaseModel",
         "--output", str(out / f"{name}.py"), "--target-python-version", "3.12",
         "--disable-timestamp", "--use-title-as-name"],
        check=True,
    )
(out / "__init__.py").write_text('"""Generated from packages/contracts/schemas. Run `make contracts`."""\n')
