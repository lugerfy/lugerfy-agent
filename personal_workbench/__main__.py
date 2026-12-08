import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "personal_workbench.app:app",
        host="127.0.0.1",
        port=int(os.environ.get("PERSONAL_WORKBENCH_PORT", "8012")),
    )
