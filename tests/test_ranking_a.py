import ranking_a as a


def test_a_uses_expected_usefulness_and_sjf_tie_breaks():
    stories = [
        dict(item_id="b", country="VN", a_vote=dict(grade=3, expected=2.4, period="planned")),
        dict(item_id="a", country="KR", a_vote=dict(grade=2, expected=2.4, period="current")),
        dict(item_id="c", country="US", a_vote=dict(grade=3, expected=2.9, period="unknown"), j3b=1.4),
        dict(item_id="d", country="GB", a_vote=dict(grade=None, period="current")),
    ]
    assert a.rank(stories, {}, freshness={"b": .9, "a": .1}) == (["b", "a", "c"], ["b", "a", "c"])


def test_a_keeps_weak_evidence_apart_from_grade_zero():
    answers = dict(a_usefulness=dict(score=0, confidence=.9, p={0: .9, 1: .1}),
                   a_evidence=.3, a_timing=dict(score=1, confidence=.9))
    assert a.vote(answers, "excerpt")["grade"] is None
    assert a.vote(dict(answers, a_evidence=.9), "excerpt")["grade"] == 0
    changed = dict(answers, a_evidence=.9, a_usefulness=dict(score=2.75, confidence=.9, p={2: .25, 3: .75}))
    assert a.vote(changed, "excerpt")["expected"] == 2.75


def test_a_keeps_country_limit_and_shared_duplicate_clusters():
    stories = [dict(item_id=i, country=country, a_vote=dict(grade=3, period="current"))
               for i, country in [("a", "KR"), ("b", "KR"), ("c", "KR"), ("d", "JP"), ("e", "GB")]]
    ranked, email = a.rank(stories, {"a": "duplicate", "d": "duplicate"})
    assert ranked == ["a", "b", "e", "c"]
    assert email == ["a", "b", "e"]
