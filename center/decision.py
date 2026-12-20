"""Required two-stage edge policy; scores stay separate and are not averaged."""
import math

POLICY = 'rbt3_fusion_then_macbert_v1'
RULE = 'RBT3 emotion fusion >= 0.5 THEN MacBERT semantic score >= 0.5'
OLD_QWEN_POLICY = 'rbt3_fusion_then_qwen35_2b_q8_v1'
QWEN_POLICY = 'rbt3_fusion_then_qwen35_2b_clean_v2_q8'
QWEN_RULE = 'RBT3 emotion fusion >= 0.5 THEN fine-tuned Qwen3.5-2B Q8_0 risk=true'
QWEN_POLICY_0715 = 'rbt3_fusion0715_then_qwen35_2b_clean_v2_q8'
QWEN_RULE_0715 = 'RBT3 emotion fusion >= 0.715 THEN fine-tuned Qwen3.5-2B Q8_0 risk=true'
QWEN_POLICY_0610 = 'rbt3_profanity_anger0610_then_qwen35_2b_clean_v2_q8'
QWEN_RULE_0610 = '0.60*RBT3 semantic + 0.20*profanity + 0.20*angry >= 0.610 THEN fine-tuned Qwen3.5-2B Q8_0 risk=true'
QWEN_POLICY_SEMANTIC_098 = 'rbt3_profanity_anger0610_semantic098_then_qwen35_2b_clean_v2_q8'
QWEN_POLICY_SEMANTIC_095 = 'rbt3_profanity_anger0610_semantic095_then_qwen35_2b_clean_v2_q8'
NON_ANGRY_PROFANITY_FLOORS = {QWEN_POLICY_SEMANTIC_098: .98, QWEN_POLICY_SEMANTIC_095: .95}
THREE_BRANCH_POLICIES = (QWEN_POLICY_0610, *NON_ANGRY_PROFANITY_FLOORS)
CLEAN_QWEN_POLICIES = (QWEN_POLICY, QWEN_POLICY_0715, *THREE_BRANCH_POLICIES)
RULES = {POLICY: RULE, OLD_QWEN_POLICY: QWEN_RULE, QWEN_POLICY: QWEN_RULE,
         QWEN_POLICY_0715: QWEN_RULE_0715, QWEN_POLICY_0610: QWEN_RULE_0610,
         **{policy: (QWEN_RULE_0610.split(' THEN ', 1)[0] +
                      f' AND (angry=1 OR profanity=0 OR RBT3 semantic >= {floor:.2f})' +
                      ' THEN fine-tuned Qwen3.5-2B Q8_0 risk=true')
            for policy, floor in NON_ANGRY_PROFANITY_FLOORS.items()}}


def rule_for(policy):
    if policy not in RULES: raise ValueError('Unknown decision policy: ' + str(policy))
    return RULES[policy]

def semantic_guard_passes(policy, semantic, profanity, angry):
    floor = NON_ANGRY_PROFANITY_FLOORS.get(policy)
    return floor is None or angry == 1 or profanity == 0 or semantic >= floor


def serial_candidate(result):
    if not isinstance(result, dict): return False
    policy = result.get('decision_policy')
    if (result.get('status') != 'complete' or policy not in RULES or
            result.get('review_candidate') is not True):
        return False
    models = result.get('models', {})
    if not isinstance(models, dict): return False
    if policy in THREE_BRANCH_POLICIES:
        row = models.get('rbt3', {})
        if not isinstance(row, dict) or row.get('status') != 'complete' or row.get('review_candidate') is not True:
            return False
        for field in ('semantic_score', 'profanity_score', 'gate_score'):
            value = row.get(field)
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                    not math.isfinite(value) or not 0 <= value <= 1):
                return False
        angry = row.get('angry_indicator')
        if type(angry) is not int or angry not in (0, 1): return False
        expected = .60*row['semantic_score'] + .20*row['profanity_score'] + .20*angry
        if abs(row['gate_score']-expected) > 1e-6 or row['gate_score'] < .610:
            return False
        if row.get('threshold') != .610: return False
        if not semantic_guard_passes(policy, row['semantic_score'], row['profanity_score'], angry):
            return False
    required = [] if policy in THREE_BRANCH_POLICIES else [('rbt3', 'fusion_score')]
    if policy == POLICY: required.append(('macbert', 'semantic_score'))
    for name, field in required:
        row = models.get(name, {})
        if not isinstance(row, dict): return False
        score = row.get(field)
        minimum = .715 if name == 'rbt3' and policy == QWEN_POLICY_0715 else .5
        if (row.get('status') != 'complete' or row.get('review_candidate') is not True or
                isinstance(score, bool) or not isinstance(score, (int, float)) or
                not math.isfinite(score) or not minimum <= score <= 1):
            return False
    if policy in (OLD_QWEN_POLICY, *CLEAN_QWEN_POLICIES):
        row = models.get('qwen35_2b', {})
        if (not isinstance(row, dict) or row.get('status') != 'complete' or
                row.get('risk') is not True or row.get('review_candidate') is not True or
                row.get('format_valid') is not True):
            return False
    return True
