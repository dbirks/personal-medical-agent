
import os as _os

# Pydantic AI prints a promotional banner on first agent run; this is a local CLI/server app.
_os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
