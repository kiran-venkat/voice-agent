"""Topic predictor (knowledge.topics): keyword map written from the corpus only."""
from knowledge.loaders import TOPICS
from knowledge.topics import MAX_TOPICS, TOPIC_PATTERNS, matched_topics, predict_topics


def test_off_topic_question_has_no_prediction() -> None:
    """Nothing in the map matches an off-topic question: None means no filter."""
    assert predict_topics("what is the capital of Mongolia") is None
    assert predict_topics("") is None


def test_union_of_matched_entries() -> None:
    """A price question about a vaccine gets the fee topics plus services."""
    assert predict_topics("how much is a flu shot") == {"pricing", "policies", "services"}
    assert predict_topics("where can I park") == {"general"}


def test_too_wide_a_union_is_not_confident() -> None:
    """More than MAX_TOPICS topics: no prediction, even though entries matched."""
    q = "how much does it cost to fast before a blood test with insurance"
    assert len(matched_topics(q)) > MAX_TOPICS
    assert predict_topics(q) is None


def test_every_entry_uses_corpus_topics() -> None:
    """Every topic in the map is one of the six corpus topics."""
    assert all(topics <= TOPICS for _, topics in TOPIC_PATTERNS)
