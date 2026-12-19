import asyncio

import pytest

from backend.benchmark import compare


@pytest.mark.parametrize("scenario", ["queueBlocked", "staleProjection", "workerStopped",
                                      "missingEffect", "restrictedRepair"])
def test_matched(tmp_path, scenario):
    report = asyncio.run(compare("ticket", scenario, directory=tmp_path))
    base, candidate = report["baseline"], report["candidate"]
    for result in (base, candidate):
        assert result["attempts"] <= 2 and result["ticks"] <= 30
        assert result["duplicates"] == 0
        if not result["verified"]:
            assert result["recoveryTicks"] is None
    if scenario in {"queueBlocked", "staleProjection"}:
        assert base["detectedTick"] is None and candidate["verified"]
    if scenario == "workerStopped":
        assert base["verified"] and candidate["verified"]
    if scenario in {"restrictedRepair", "missingEffect"}:
        assert not candidate["verified"]
    assert not list(tmp_path.iterdir())
