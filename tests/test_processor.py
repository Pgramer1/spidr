"""Delivery tracking: a snapshot must not get ahead of what the broker acknowledged."""

import pytest

from spidr.stream.processor import Publisher


class FakeProducer:
    def __init__(self, full_for=0, undelivered=0, error=None):
        self.full_for, self.undelivered, self.error = full_for, undelivered, error
        self.sent, self.callbacks = [], []

    def produce(self, topic, key, value, on_delivery):
        if self.full_for:
            self.full_for -= 1
            raise BufferError("queue full")
        self.sent.append((topic, key))
        self.callbacks.append(on_delivery)

    def poll(self, _timeout):
        return 0

    def flush(self, _timeout):
        for cb in self.callbacks:
            cb(self.error, None)
        self.callbacks = []
        return self.undelivered


def test_confirm_passes_when_everything_is_acknowledged_and_retries_a_full_queue():
    fake = FakeProducer(full_for=2)
    pub = Publisher(fake)
    pub.publish("scores", [{"src": "a"}, {"src": "b"}])
    pub.confirm()
    assert fake.sent == [("scores", "a"), ("scores", "b")]  # in order, none dropped


@pytest.mark.parametrize("kw", [{"undelivered": 1}, {"error": "broker down"}])
def test_confirm_raises_when_a_score_was_not_delivered(kw):
    pub = Publisher(FakeProducer(**kw))
    pub.publish("scores", [{"src": "a"}])
    with pytest.raises(RuntimeError):
        pub.confirm()
