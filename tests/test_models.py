import pytest

from peyknotif import Notification, PeykValidationError, build_targets
from peyknotif.models import normalize_notification


def bad(**fields):
    with pytest.raises(PeykValidationError):
        normalize_notification(fields)


def test_dataclass_drops_unset_fields():
    assert Notification(title="سلام", priority="high").to_dict() == {"title": "سلام", "priority": "high"}


def test_notification_rules_match_the_docs():
    assert normalize_notification({"title": "x"}) == {"title": "x"}
    assert normalize_notification({"silent": True, "data": {"action": "sync"}})
    bad()                                             # nothing to show
    bad(silent=True)                                  # silent needs data
    bad(title="x", titel="typo")                      # unknown fields are rejected
    bad(title="x", image="http://cdn.example.com/a.png")
    bad(title="x", color="red")
    bad(title="x", priority="urgent")
    bad(title="x", ttl=28 * 24 * 3600 + 1)
    bad(title="x", actions=[{"id": str(i), "title": "t"} for i in range(5)])
    bad(title="x", actions=[{"id": "a"}])
    bad(title="x", interruption_level="loud")
    bad(title="x", badge=True)                        # bool is not an int
    bad(title="x", data="not-an-object")


def test_valid_full_notification():
    note = Notification(
        title="جمعه‌ی سیاه", body="تا ۵۰٪ تخفیف", image="https://cdn.example.com/bf.jpg", color="#E53935",
        priority="high", ttl=86400, tag="promo", actions=[{"id": "shop", "title": "خرید"}],
        interruption_level="time-sensitive", android={"notification": {"ticker": "!"}},
    )
    assert normalize_notification(note)["ttl"] == 86400


def test_targets_builder():
    assert build_targets(user_ids="42") == {"user_ids": ["42"]}
    assert build_targets(user_ids=["1", 2], topics="news", all=True) == {"user_ids": ["1", "2"], "topics": ["news"], "all": True}
    assert build_targets({"device_ids": ["d1"]}) == {"device_ids": ["d1"]}
    assert build_targets(tokens=[{"platform": "android", "token": "t"}])["tokens"][0]["platform"] == "android"


def test_targets_validation():
    for kwargs in ({}, {"user_ids": []}, {"tokens": [{"platform": "symbian", "token": "t"}]},
                   {"user_ids": [str(i) for i in range(1001)]}, {"targets": {"everyone": True}}):
        with pytest.raises(PeykValidationError):
            build_targets(**kwargs)
    assert build_targets(all=True) == {"all": True}  # `all` is not counted against the 1000 limit
