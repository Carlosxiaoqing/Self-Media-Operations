import os
import tempfile

# 必须在导入 app 之前设置，让测试用独立的数据目录
os.environ["SMO_DATA_DIR"] = tempfile.mkdtemp(prefix="smo-test-")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")

import json  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from app.services import tasks  # noqa: E402

tasks.SYNC = True  # 测试里 AI 任务同步执行，便于断言

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def load():
    return lambda name: json.loads((FIX / name).read_text(encoding="utf-8"))


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from sqlmodel import SQLModel

    from app.db import engine
    from app.main import app

    SQLModel.metadata.drop_all(engine)
    with TestClient(app) as c:
        yield c
