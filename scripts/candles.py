"""Line index calculations shared by the activity snapshot and market board."""
from collections.abc import Iterable
from typing import Any


def build_candle(opening: int, commits: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Summarize ordered commits, counting each commit's additions before its deletions."""
    high = low = close = opening
    additions = deletions = count = 0
    for commit in commits:
        added, deleted = commit["additions"], commit["deletions"]
        close += added
        high = max(high, close)
        close -= deleted
        low = min(low, close)
        additions += added
        deletions += deleted
        count += 1
    return {"open": opening, "high": high, "low": low, "close": close,
            "additions": additions, "deletions": deletions, "commits": count}
