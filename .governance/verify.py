"""Verify committed snapshot integrity only; this does not prove freshness."""
import hashlib
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parent
lock = json.loads((root / 'rules.lock.json').read_text(encoding='utf-8'))
expected = lock.get('sha256', '')
if not re.fullmatch(r'[0-9a-f]{64}', expected):
    raise SystemExit('FAIL: invalid snapshot hash in lock')
actual = hashlib.sha256((root / 'user-rules.md').read_bytes()).hexdigest()
if actual != expected:
    raise SystemExit(f'FAIL: snapshot hash mismatch; expected {expected}, actual {actual}')
print(f'PASS: snapshot {lock["version"]} integrity {actual}')
print('Freshness requires a separate authorized-maintainer verification.')
