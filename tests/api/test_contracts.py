import unittest
from pydantic import ValidationError
from backend.contracts import Decision
from backend.main import health


class Contracts(unittest.TestCase):
    def setUp(self):
        self.data = dict(stepId="s", runId="r", serviceId="a", expectedRevision=1,
                         expectedControlEpoch=0, hypotheses=[], evidenceIds=[],
                         command={"name": "wait", "ticks": 1}, reason="Pending")

    def test_round_trip(self):
        self.assertEqual(Decision.model_validate(self.data).model_dump(by_alias=True), self.data)

    def test_rejections(self):
        for override in [
            {"role": "admin"}, {"expectedRevision": True},
            {"command": {"name": "wait", "ticks": True}},
            {"command": {"name": "shell"}},
            {"command": {"name": "replayStage", "target": {"serviceId": "a"}}},
            {"command": {"name": "inspectHealth", "target": {"serviceId": "b"}}},
        ]:
            with self.subTest(override=override), self.assertRaises(ValidationError):
                Decision.model_validate(self.data | override)

    def test_health(self):
        self.assertEqual(health()["engine"], "unavailable")
