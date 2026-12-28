import os, tempfile
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/test.db")
os.environ.setdefault("LLM_MODE", "mock")
os.environ.setdefault("EXPEDIA_MODE", "mock")
