from collections import Counter

from app.recorder import load_script


def test_script_structure_and_counts():
    script = load_script()
    sentences = script["sentences"]
    assert len(sentences) == 200

    ids = [s["id"] for s in sentences]
    assert len(ids) == len(set(ids))

    texts = [s["text"].strip() for s in sentences]
    assert len(texts) == len(set(texts))

    cats = Counter(s["category"] for s in sentences)
    assert cats["감정 대표"] == 5
    assert cats["한국어 발음"] == 105
    assert cats["방송 말투"] == 60
    assert cats["한·영 혼용"] + cats["한·일 혼용"] == 30

    emotions = {s["emotion"] for s in sentences if s["category"] == "감정 대표"}
    assert emotions == {"차분", "하이텐션", "당황", "장난", "속삭임"}

    for s in sentences:
        assert s["lang"] == "ko"
        assert s["guide"].strip()
        assert 15 <= len(s["text"]) <= 90
