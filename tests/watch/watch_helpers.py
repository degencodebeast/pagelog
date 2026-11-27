from pathlib import Path

from pagelog.watch import scoring

FIX = Path(__file__).parent.parent / "fixtures" / "07"
CHAT_ID = "TEST-CHAT-ID-0000"
REAL_SCORE = scoring.score
