"""Write the API's OpenAPI schema for the web client's generated types.

uv run --extra stream python scripts/export_types.py   # then, in web/: npm run gen:types
"""

import json
from pathlib import Path

from spidr.serve.api import create_app
from spidr.serve.state import Feed, GraphReplica
from spidr.stream.common import Settings

if __name__ == "__main__":
    app = create_app(Settings(redis_url=""), Feed(), GraphReplica(None), start_background=False)
    out = Path("web/src/api/openapi.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=1) + "\n")
    print(f"wrote {out}")
