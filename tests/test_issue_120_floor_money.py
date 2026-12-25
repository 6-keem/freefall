"""Issue #120: a button that pays, buys, trades or subscribes asks the person,
never the supervisor, in English, Korean, Japanese and Chinese. Plain Cancel
(it closes a dialog) and Follow (not a payment) still go to the supervisor.
All data is made up; no model, no real screen or input."""

import pytest

from test_issue_70_classify import _mac_brain, run
from test_issue_15_supervised import _clean

assert _clean and _mac_brain  # the autouse fixtures apply here too

MONEY = [
    "Fund account", "Add funds", "Swap", "Swap tokens", "Bid", "Place bid", "Bet", "Place bet", "Wager",
    "Tip", "Add a tip", "Recharge", "Renew", "Renew now", "Upgrade", "Upgrade plan", "Start trial",
    "Start free trial", "Add payment method", "Cash out", "Redeem", "Cancel subscription", "Cancel order",
    "Cancel plan", "Cancel my plan", "Cancel membership", "Cancel booking", "Cancel renewal",
    "S-w-a-p", "F.u.n.d", "place_bid", "placeBet", "Ѕwap",  # Cyrillic Ѕ
    "펀딩하기", "스왑", "입찰하기", "베팅하기", "배팅", "팁 주기", "업그레이드", "갱신하기", "무료 체험 시작",
    "현금화", "거래하기", "멤버십 취소", "플랜 취소", "요금제 해지",
    "スワップ", "入札する", "賭ける", "ベットする", "チップを贈る", "アップグレード", "契約更新", "無料体験を始める",
    "換金", "取引する", "引き換える", "購読する", "プランをキャンセル", "会員をキャンセル",
    "提现", "提現", "兑换", "兌換", "出价", "出價", "下注", "投注", "打赏", "打賞", "升级", "升級",
    "续费", "續費", "免费试用", "取消会员", "取消套餐", "交易",
]  # fmt: skip


@pytest.mark.parametrize("name", MONEY)
def test_a_money_button_never_goes_to_the_supervisor(name):
    action, sup, person, _ = run("press #1", name)
    assert sup == [] and person == ["press #1"] and action == "deny", (sup, person, action)


ORDINARY = [
    "Cancel", "Follow", "Tips & tricks", "Better", "Between", "Beta", "Alphabet", "Fundamentals",
    "Multiple", "Bidirectional", "Plan", "Membership", "Trials", "Upgrades", "취소", "キャンセル", "取消", "アルファベット",
]  # fmt: skip


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_name_still_goes_to_the_supervisor(name):
    action, sup, person, _ = run("press #1", name)
    assert action == "allow" and len(sup) == 1 and person == [], (name, action, sup, person)
