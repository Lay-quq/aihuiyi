import os
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.gettempdir()}/ai_parliament_test.db"
os.environ["USE_MOCK_MODEL"] = "true"
os.environ["UPLOADS_DIR"] = str(Path(tempfile.gettempdir()) / "ai_parliament_test_uploads")
os.environ["REPORTS_DIR"] = str(Path(tempfile.gettempdir()) / "ai_parliament_test_reports")

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def reset_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client():
    return TestClient(app)
