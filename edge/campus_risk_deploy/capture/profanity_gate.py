"""Fixed local profanity lexicon for the three-branch 0.610 gate."""

import re


FULL = {
    '操你妈': 1.00, '你妈逼': 1.00, '你妈了个逼': 1.00,
    '傻逼': .95, '草你妈': .90, '傻比': .80,
    '他妈的': .75, '妈的': .55,
}
FRAGMENT = {
    '操你': .65, '草你': .60, '妈逼': .60,
    '他妈': .35, '你妈': .25,
}


def profanity_score(text):
    """Return (score, tier, term); overlaps/repetitions never accumulate."""
    normalized = re.sub(r'\s+', '', text)
    hits = []
    for tier, terms in (('full', FULL), ('fragment', FRAGMENT)):
        for term, score in terms.items():
            for match in re.finditer(re.escape(term), normalized):
                if term in ('你妈', '他妈') and normalized[match.end():].startswith('妈'):
                    continue
                if term == '妈的' and match.start() > 0 and normalized[match.start()-1] == '妈':
                    continue
                hits.append((score, len(term), tier, term))
    if not hits:
        return 0.0, None, None
    score, _, tier, term = max(hits)
    return score, tier, term


def three_branch_score(semantic, text, emotion):
    prof, tier, term = profanity_score(text)
    angry = int(emotion == '<|ANGRY|>')
    score = .60*semantic + .20*prof + .20*angry
    return score, prof, angry, tier, term
