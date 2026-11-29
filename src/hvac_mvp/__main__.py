"""同一個 hvac-mvp image，用不同 command 啟動不同角色。"""

import importlib
import sys

ROLES = {
    "migrate": "hvac_mvp.migrate",
    "simulator": "hvac_mvp.simulator",
    "bridge": "hvac_mvp.bridge",
    "ingest": "hvac_mvp.ingest",
    "shadow": "hvac_mvp.shadow",
    "scheduler": "hvac_mvp.scheduler",
    "api": "hvac_mvp.api",
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in ROLES:
        sys.exit(f"usage: hvac-mvp {{{'|'.join(ROLES)}}}")
    importlib.import_module(ROLES[sys.argv[1]]).main()


if __name__ == "__main__":
    main()
