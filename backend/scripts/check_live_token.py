"""Mint a Gemini Live ephemeral token for each persona and print what was locked into it.

Usage (from backend/):  ../.venv/bin/python scripts/check_live_token.py [persona-id]
Needs GEMINI_API_KEY (and optionally GEMINI_VOICE / GEMINI_LIVE_MODEL) in backend/.env.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, live  # noqa: E402
from app.personas import PERSONAS  # noqa: E402

if not config.GEMINI_API_KEY:
    sys.exit("GEMINI_API_KEY is empty. Add it to backend/.env first.")

wanted = sys.argv[1:] or list(PERSONAS)
print(f"model={config.GEMINI_LIVE_MODEL} voice={config.GEMINI_VOICE}")
for pid in wanted:
    persona = PERSONAS[pid]
    try:
        result = live.mint_token(persona)
    except Exception as exc:  # HTTPException carries the useful text in .detail
        sys.exit(f"{pid}: FAILED - {getattr(exc, 'detail', exc)}")
    print(f"{pid}: OK  expires={result['expiresAt']}  tools={len(result['tools'])}  token={result['token'][:18]}...")
