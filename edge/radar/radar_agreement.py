"""Accumulate the two model votes over a common decision interval."""

THRESHOLD = 0.5
LIVE_WINDOWS = 5
RISK = 'agreed_risk'
REVIEW = 'model_disagreement'
DAILY = 'agreed_daily'


class RadarAgreement:
    def __init__(self):
        self.rad_run = 0
        self.rad_vote = False
        self.xrf_vote = False

    def push(self, radhar, xrf55):
        self.rad_run = self.rad_run + 1 if radhar >= THRESHOLD else 0
        rad_new = not self.rad_vote and self.rad_run >= 3
        xrf_new = not self.xrf_vote and xrf55 >= THRESHOLD
        self.rad_vote |= rad_new
        self.xrf_vote |= xrf_new
        return rad_new or xrf_new

    def decision(self):
        if self.rad_vote and self.xrf_vote:
            return RISK
        if self.rad_vote or self.xrf_vote:
            return REVIEW
        return DAILY
