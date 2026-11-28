import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_tmp = tempfile.mkdtemp(prefix="parkvision-test-")
os.environ.setdefault("DATA_DIR", os.path.join(_tmp, "data"))
os.environ.setdefault("RECEIPTS_DIR", os.path.join(_tmp, "receipts"))
os.environ.setdefault("ADMIN_PASSWORD", "test-password")
os.environ.setdefault("PARKVISION_MODE", "demo")
