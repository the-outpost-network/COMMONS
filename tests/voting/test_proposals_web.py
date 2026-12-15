"""The Votes tab in the browser: propose, one-tap vote, open and secret votes, results, log."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from tests.conftest import SERVER, VOTING, sign_in, votes_cast

from app.base import members, textfmt
from app.base.models import ConfigKV, DecisionLog, User, utcnow
from app.notifications.models import Notification
from app.voting import governance, proposals, vote_chat
from app.voting.models import Proposal, Vote

BASE = "https://commons.example.test"


@pytest.fixture
def voting(db):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    db.commit()


class Browser:
    """One signed-in member with their own cookies and CSRF token."""

    def __init__(self, app, fake_matrix, db, signer, name: str, roles=()):
        self.member = members.add_member(
            db, f"@{name}:{SERVER}", name.title(), roles, signer=signer
        )
        db.commit()
        self.client = TestClient(app, base_url=BASE)
        fake_matrix.user_id = self.member.matrix_user_id
        assert sign_in(self.client, fake_matrix).status_code == 303
        page = self.client.get("/").text
        self.csrf = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)

    def get(self, url: str):
        return self.client.get(url, follow_redirects=False)

    def post(self, url: str, data: dict, csrf: bool = True):
        if csrf:
            data = {**data, "csrf_token": self.csrf}
        return self.client.post(url, data=data, follow_redirects=False)

    def vote(self, pid: int, choice, back: str = "detail"):
        return self.post(f"/proposals/{pid}/vote", {"choice": str(choice), "back": back})


@pytest.fixture
def people(app, client, fake_matrix, db, log_signer, voting):
    def browser(name, *roles):
        return Browser(app, fake_matrix, db, log_signer, name, roles)

    return {"board": browser("bo", "board"), "anna": browser("anna"), "ben": browser("ben")}


NEW = {
    "days": "3",
    "ballots": "open",
    "question": "Raise the firewood alert to 8 baskets?",
    "why": "This week the alert at 5 came a day too late.",
    "option_1": "Yes",
    "option_2": "No",
    "option_3": "",
    "option_4": "",
}


def open_via_web(who: Browser, **changes) -> int:
    r = who.post("/proposals", {**NEW, **changes})
    assert r.status_code == 303, r.text
    return int(re.match(r"/proposals/(\d+)\?done=opened", r.headers["location"]).group(1))


def option_ids(db, proposal_id: int) -> list[int]:
    return [o.id for o in db.get(Proposal, proposal_id).options]


def unescape(text: str) -> str:
    return text.replace("&#39;", "'").replace("&#34;", '"').replace("&amp;", "&")


# --- proposing -----------------------------------------------------------------


def test_any_member_proposes_and_others_vote_with_one_tap(db, people):
    anna, ben = people["anna"], people["ben"]
    pid = open_via_web(anna)
    page = unescape(ben.get(f"/proposals/{pid}").text)
    assert "Raise the firewood alert to 8 baskets?" in page
    assert "This week the alert at 5 came a day too late." in page
    # Sign-in takes names from the Matrix profile; the fake one has none, so ids show.
    assert f"Proposed by @anna:{SERVER}" in page
    assert "Open vote" in page
    assert 'name="choice" value="abstain"' in page

    yes, no = option_ids(db, pid)
    r = ben.vote(pid, yes, back="list")
    assert r.status_code == 303
    assert r.headers["location"] == f"/proposals?done=voted&p={pid}#vote-{pid}"
    page = unescape(ben.get(r.headers["location"]).text)
    assert "Your vote on “Raise the firewood alert to 8 baskets?” is in: Yes." in page
    assert f'value="{yes}" aria-pressed="true">✓ Yes' in page

    assert ben.vote(pid, no).status_code == 303
    assert anna.vote(pid, "abstain").status_code == 303
    assert {(v.user_id, v.option_id) for v in votes_cast(db)} == {
        (ben.member.id, no),
        (anna.member.id, None),
    }  # ben's first vote is replaced, without a history
    kinds = list(db.scalars(select(DecisionLog.kind).order_by(DecisionLog.seq)))
    assert kinds[-4:] == ["proposal.opened", "vote.cast", "vote.changed", "vote.cast"]


def test_new_form_offers_the_length_open_or_secret_and_yes_no(people):
    page = unescape(people["anna"].get("/proposals/new").text)
    assert 'name="days"' in page
    assert '<input type="radio" name="ballots" value="open" checked>' in page
    assert 'name="ballots" value="secret"' in page
    assert 'name="anonymous"' not in page
    assert page.count('name="option_') == 4  # 2 + extra_options
    assert 'name="option_1" value="Yes"' in page
    assert 'name="option_2" value="No"' in page
    # The required share is one of four rules and starts at the community's default.
    assert 'name="required_share"' in page
    assert '<option value="more_than_half" selected>More than half</option>' in page
    for words in ("At least two thirds", "At least three quarters", "Everyone who votes"):
        assert f">{words}</option>" in page
    assert "default is more than half" in page


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"option_2": ""}, "2 to 4 options"),
        ({"question": "  "}, "question can't be empty"),
        ({"question": "x" * 141}, "at most 140"),
        ({"option_2": "yes"}, "different"),
        ({"option_2": "Abstain"}, "always offered"),
        ({"ballots": "public"}, "Choose an open or a secret vote."),
        ({"days": "31"}, "Choose the day voting runs until."),
        ({"days": "0"}, "Choose the day voting runs until."),
        ({"days": "x"}, "Choose the day voting runs until."),
        ({"required_share": "66.67"}, "the required share must be one of"),
    ],
)
def test_bad_proposals_show_the_form_again(db, people, changes, message):
    r = people["anna"].post("/proposals", {**NEW, **changes})
    assert r.status_code == 400
    assert message in unescape(r.text)
    assert "This week the alert at 5 came a day too late." in unescape(r.text)
    assert db.scalar(select(Proposal.id)) is None


def test_two_of_three_decide_at_least_two_thirds(db, people):
    anna = people["anna"]
    pid = open_via_web(anna, required_share="two_thirds")
    assert db.get(Proposal, pid).required_share == "two_thirds"
    page = unescape(anna.get(f"/proposals/{pid}").text)
    assert "Needs at least two thirds of the votes" in page
    assert "An answer needs at least two thirds of the votes." in page
    yes, no = option_ids(db, pid)
    for who, choice in ((anna, yes), (people["ben"], yes), (people["board"], no)):
        assert who.vote(pid, choice).status_code == 303
    page = unescape(anna.get(f"/proposals/{pid}").text)
    assert "<b>2</b> · 66.67 %" in page
    assert "<b>1</b> · 33.33 %" in page
    assert "Decided: Yes · 66.67 %" in page
    # Left empty, the community's default applies.
    default = open_via_web(anna, question="Keep the default?", required_share="")
    assert db.get(Proposal, default).required_share == "more_than_half"


def test_two_of_three_are_not_everyone(db, people):
    pid = open_via_web(people["anna"], required_share="unanimous")
    yes, no = option_ids(db, pid)
    people["anna"].vote(pid, yes)
    people["ben"].vote(pid, yes)
    page = unescape(people["anna"].get(f"/proposals/{pid}").text)
    assert "“Yes” is ahead with every vote. If it stays there, Yes is decided." in page
    people["board"].vote(pid, no)
    page = unescape(people["anna"].get(f"/proposals/{pid}").text)
    assert "No decision · no answer reached the share" in page


@pytest.mark.parametrize(("n", "of", "text"), [
    (2, 3, "66.67"), (1, 3, "33.33"), (1, 2, "50"), (3, 4, "75"), (0, 0, "0"), (5, 5, "100"),
    (1, 6, "16.67"), (1, 8, "12.5"),
])  # fmt: skip
def test_shares_are_rounded_to_the_nearest(n, of, text):
    assert proposals.share_text(n, of) == text


def test_overlong_fields_are_refused(db, people):
    r = people["anna"].post("/proposals", {**NEW, "question": "x" * 5000})
    assert r.status_code == 400
    assert db.scalar(select(Proposal.id)) is None


def test_closing_time_is_chosen_and_shown_in_local_time(db, people):
    now = utcnow()
    pid = open_via_web(people["anna"], days="2", question="Host the choir?")
    p = db.get(Proposal, pid)
    assert timedelta(days=2) <= p.closes_at - now <= timedelta(days=3)
    local = p.closes_at.astimezone(ZoneInfo("Europe/Stockholm")).strftime("%d.%m.%y %H:%M")
    page = people["ben"].get(f"/proposals/{pid}").text
    assert local.endswith(" 23:59")
    shown = textfmt.web_time(p.closes_at, ZoneInfo("Europe/Stockholm"))
    assert f"Closes {shown}" in unescape(page)
    assert "Europe/Stockholm time" in page


# --- open and secret votes --------------------------------------------------------


def test_an_open_vote_shows_who_chose_what(db, people):
    board, anna, ben = people["board"], people["anna"], people["ben"]
    pid = open_via_web(board)
    yes, _ = option_ids(db, pid)
    assert "Nobody has voted yet." in ben.get(f"/proposals/{pid}").text
    anna.vote(pid, yes)
    page = unescape(ben.get(f"/proposals/{pid}").text)
    assert "Who chose what" in page
    assert f"@anna:{SERVER}: Yes" in page
    assert "<b>1</b> · 100 %" in page
    assert "Everyone sees your choice, and you can change it" in page
    mine = unescape(anna.get(f"/proposals/{pid}").text)
    assert "Yes</b> · your vote" in mine


def test_nobody_sees_who_voted_what_in_a_secret_vote(db, people):
    board, anna, ben = people["board"], people["anna"], people["ben"]
    pid = open_via_web(board, ballots="secret", question="Secret one?")
    assert db.get(Proposal, pid).secret
    yes, no = option_ids(db, pid)
    r = anna.vote(pid, yes)
    assert "It is secret and final" in unescape(anna.get(r.headers["location"]).text)
    for who in (board, ben, anna):  # not even the board, not even herself
        for url in (f"/proposals/{pid}", "/proposals", "/"):
            page = unescape(who.get(url).text)
            assert f"@anna:{SERVER}: " not in page, url
            assert "· your vote" not in page, url
            assert "Who chose what" not in page, url
    page = unescape(anna.get(f"/proposals/{pid}").text)
    assert "Secret vote" in page
    assert "You have voted." in page
    assert f'action="/proposals/{pid}/vote"' not in page  # final
    assert anna.vote(pid, no).status_code == 400
    (vote,) = votes_cast(db)
    assert (vote.user_id, vote.option_id) == (None, yes)


def test_log_page_lists_the_vote_but_no_ballots(db, people):
    board, anna = people["board"], people["anna"]
    pid = open_via_web(board, option_1="Definitely", option_2="Never")
    anna.vote(pid, option_ids(db, pid)[1])
    page = unescape(board.get("/log").text)
    assert "Opened the vote “Raise the firewood alert to 8 baskets?”" in page
    assert "Voted on" not in page
    assert "vote.cast" not in page


# --- closing and results ---------------------------------------------------------


def test_last_vote_closes_and_shows_the_result(db, people):
    board, anna, ben = people["board"], people["anna"], people["ben"]
    pid = open_via_web(board)
    yes, no = option_ids(db, pid)
    for who, choice in ((board, yes), (anna, yes), (ben, "abstain")):
        assert who.vote(pid, choice).status_code == 303
    page = unescape(anna.get(f"/proposals/{pid}").text)
    assert "Decided: Yes · 100 %" in page
    assert "1 abstained (not counted)" in page
    assert f'action="/proposals/{pid}/vote"' not in page
    assert "You voted Yes." in page
    r = anna.vote(pid, no)
    assert r.status_code == 400
    assert "votes are no longer taken" in r.text


@pytest.mark.parametrize(
    ("choices", "result"),
    [((1, 2, "abstain"), "No decision · a tie"), (("abstain",) * 3, "No decision · nobody voted")],
)
def test_no_decision_is_explained(db, people, choices, result):
    pid = open_via_web(people["board"])
    ids = option_ids(db, pid)
    for who, choice in zip(people.values(), choices, strict=True):
        who.vote(pid, choice if choice == "abstain" else ids[choice - 1])
    assert result in people["anna"].get(f"/proposals/{pid}").text


def test_when_no_wins_every_place_says_no_is_decided(db, people):
    board, anna, ben = people["board"], people["anna"], people["ben"]
    pid = open_via_web(board)
    yes, no = option_ids(db, pid)
    anna.vote(pid, no)
    ben.vote(pid, no)
    open_page = unescape(anna.get(f"/proposals/{pid}").text)
    assert "“No” is ahead with more than half. If it stays there, No is decided." in open_page

    board.vote(pid, yes)  # everyone has voted: it closes
    db.expire_all()
    p = db.get(Proposal, pid)
    assert p.status == "closed"
    decided = "Decided: No · 66.67 %"
    tz = ZoneInfo("UTC")
    closed_message = db.scalar(select(Notification).where(Notification.kind == "vote.closed"))
    places = {
        "list": unescape(anna.get("/proposals").text),
        "vote page": unescape(anna.get(f"/proposals/{pid}").text),
        "decided filter": unescape(anna.get("/proposals?outcome=decided").text),
        # The signed entry under Details keeps its words; the line members read changes.
        "log": re.search(r"Closed “[^<]*", unescape(anna.get("/log").text)).group(0),
        "chat": vote_chat.vote_message(db, closed_message, utcnow(), tz)["facts"],
        "room": vote_chat.room_result(db, p),
        "assistant": vote_chat.for_model(db, p, tz),
    }
    for place, text in places.items():
        assert decided in text, place
        for word in ("passed", "Passed", "rejected", "Rejected"):
            assert word not in text, (place, word)
    assert places["log"] == f"Closed “{NEW['question']}”: {decided}, 3 votes cast, 0 abstained"
    undecided = unescape(anna.get("/proposals?outcome=undecided").text)
    assert NEW["question"] not in undecided[undecided.index("Past votes") :]


def test_one_vote_cast_is_singular(db, people):
    pid = open_via_web(people["board"])
    yes, _ = option_ids(db, pid)
    people["anna"].vote(pid, yes)
    people["ben"].vote(pid, "abstain")
    page = unescape(people["anna"].get(f"/proposals/{pid}").text)
    assert "% of 1 vote cast" in page


STOCKHOLM = ZoneInfo("Europe/Stockholm")


def test_the_form_shows_the_day_each_length_closes(people):
    page = unescape(people["anna"].get("/proposals/new").text)
    now = utcnow()
    for n in (1, 2, 30):
        day = proposals.day_text(governance.closing_time(now, n, STOCKHOLM), STOCKHOLM, now)
        length = "1 day" if n == 1 else f"{n} days"
        selected = " selected" if n == VOTING["duration_days"] else ""
        assert f'<option value="{n}" {selected.strip()}>{day} ({length})</option>' in page


def test_a_day_text_names_the_weekday_and_the_year_only_when_needed():
    now = datetime(2026, 12, 1, 10, 44, tzinfo=UTC)  # Tuesday 11:44 in Stockholm
    closes = governance.closing_time(now, 1, STOCKHOLM)
    assert proposals.day_text(closes, STOCKHOLM, now) == "Wednesday, 2 December"
    next_year = governance.closing_time(datetime(2026, 12, 31, 9, 0, tzinfo=UTC), 1, STOCKHOLM)
    assert proposals.day_text(next_year, STOCKHOLM, now) == "Friday, 1 January 2027"


def test_after_midnight_the_proposer_sees_the_new_closing_day_first(db, people):
    anna = people["anna"]
    r = anna.post("/proposals", {**NEW, "shown_on": "2026-01-01"})
    assert r.status_code == 409
    assert "The day changed since the form opened: voting now runs until the end of" in (
        unescape(r.text)
    )
    assert db.scalar(select(Proposal.id)) is None
    today = re.search(r'name="shown_on" value="([0-9-]+)"', r.text).group(1)
    assert today == utcnow().astimezone(STOCKHOLM).date().isoformat()
    assert anna.post("/proposals", {**NEW, "shown_on": today}).status_code == 303


def test_the_default_length_says_how_long_voting_really_runs(people):
    page = unescape(people["anna"].get("/proposals").text)
    assert "A vote runs until the end of the day 2 days after it opens" in page


def test_a_late_close_shows_when_voting_ended(db, people, log_signer):
    anna = people["anna"]
    p = governance.open_proposal(
        db, anna.member, "Late close?", ("Yes", "No"), days=1,
        signer=log_signer, channel="web", now=utcnow() - timedelta(days=4),
    )  # fmt: skip
    db.commit()
    # COMMONS wasn't running at 23:59 and records the close 23 minutes later.
    governance.close_if_due(db, p.id, signer=log_signer, now=p.closes_at + timedelta(minutes=23))
    db.commit()
    assert p.closed_at == p.closes_at  # when voting ended, not when it was recorded
    page = unescape(anna.get("/proposals").text)
    assert textfmt.web_time(p.closes_at, STOCKHOLM) in page
    late = p.closes_at + timedelta(minutes=23)
    assert textfmt.web_time(late, STOCKHOLM) not in page


def test_when_everyone_voted_early_that_time_shows(db, people):
    pid = open_via_web(people["board"])
    yes, _ = option_ids(db, pid)
    for who in people.values():
        who.vote(pid, yes)
    db.expire_all()
    p = db.get(Proposal, pid)
    assert p.closed_at < p.closes_at


def test_past_votes_filter_and_link_to_the_log(db, people, log_signer):
    anna = people["anna"]
    old = utcnow() - timedelta(days=10)
    for question, voters in (("Old rule?", people.values()), ("Old party?", ())):
        p = governance.open_proposal(
            db, anna.member, question, ("Yes", "No"), days=1,
            signer=log_signer, channel="web", now=old,
        )  # fmt: skip
        db.commit()
        for who in voters:
            governance.cast_vote(db, who.member, p.id, p.options[0].id, signer=log_signer,
                                 channel="web", now=old)  # fmt: skip
        db.commit()
        governance.close_if_due(db, p.id, signer=log_signer)
        db.commit()
    open_via_web(anna, question="Still open?")
    page = anna.get("/proposals").text
    assert page.index("Still open?") < page.index("Past votes") < page.index("Old rule?")
    assert "Old party?" in page
    closed_seq = db.scalar(
        select(DecisionLog.seq).where(DecisionLog.kind == "proposal.closed").limit(1)
    )
    assert f'href="/log?before={closed_seq + 1}#entry-{closed_seq}"' in page
    filtered = anna.get("/proposals?outcome=undecided").text
    past = filtered[filtered.index("Past votes") :]
    assert "Old party?" in past
    assert "Old rule?" not in past
    none = anna.get("/proposals?outcome=cancelled").text
    assert "No past votes match this filter." in none


def test_vote_needs_an_option_of_this_proposal(db, people):
    board, anna = people["board"], people["anna"]
    pid, other = open_via_web(board), open_via_web(board)
    for data in ({}, {"choice": "maybe"}, {"choice": "-1"}):
        r = anna.post(f"/proposals/{pid}/vote", data)
        assert r.status_code == 400
        assert "Please choose one of the options." in r.text
    r = anna.vote(pid, option_ids(db, other)[0])
    assert r.status_code == 400
    assert "not one of this proposal" in unescape(r.text)
    assert db.query(Vote).count() == 0


def test_forms_need_the_csrf_token(db, people):
    board, anna = people["board"], people["anna"]
    assert anna.post("/proposals", NEW, csrf=False).status_code == 403
    pid = open_via_web(anna)
    yes, _ = option_ids(db, pid)
    assert anna.post(f"/proposals/{pid}/vote", {"choice": str(yes)}, csrf=False).status_code == 403
    assert board.post(f"/proposals/{pid}/cancel", {"reason": "x"}, csrf=False).status_code == 403
    db.expire_all()
    assert db.query(Vote).count() == 0
    assert db.get(Proposal, pid).status == "open"


def test_unknown_proposal_is_404(people):
    assert people["anna"].get("/proposals/999999").status_code == 404
    assert people["anna"].vote(999999, 1).status_code == 404


# --- cancelling --------------------------------------------------------------------


def test_board_cancels_with_a_reason(db, people):
    board = people["board"]
    pid = open_via_web(people["anna"])
    assert f"/proposals/{pid}/cancel" in board.get(f"/proposals/{pid}").text
    assert f"/proposals/{pid}/cancel" not in people["anna"].get(f"/proposals/{pid}").text
    r = board.post(f"/proposals/{pid}/cancel", {"reason": ""})
    assert r.status_code == 400
    assert db.get(Proposal, pid).status == "open"
    r = board.post(f"/proposals/{pid}/cancel", {"reason": "Wrong numbers in the question"})
    assert r.status_code == 303
    page = people["anna"].get(f"/proposals/{pid}").text
    assert "Reason: Wrong numbers in the question" in page
    db.expire_all()
    assert db.get(Proposal, pid).status == "cancelled"


def test_member_cannot_cancel(db, people):
    anna = people["anna"]
    pid = open_via_web(anna)
    assert anna.post(f"/proposals/{pid}/cancel", {"reason": "no"}).status_code == 403
    db.expire_all()
    assert db.get(Proposal, pid).status == "open"


# --- board tab, nav, log page --------------------------------------------------


def test_board_tab_shows_the_open_vote_closing_first(db, people):
    anna = people["anna"]
    assert "No open votes." in anna.get("/").text
    later = open_via_web(anna, question="Later one?")  # 3 days
    sooner = open_via_web(anna, days="1", question="Sooner one?")
    page = anna.get("/").text
    assert "Sooner one?" in page
    assert "Later one?" not in page
    yes = option_ids(db, sooner)[0]
    r = anna.vote(sooner, yes, back="board")
    assert (r.status_code, r.headers["location"]) == (303, "/#open-vote")
    assert later  # still open, shown on the Votes tab


def test_log_page_shows_chain_status_and_links_to_the_entry(db, people):
    pid = open_via_web(people["anna"])
    page = people["anna"].get("/log").text
    assert "Chain verified: all" in page
    seq = db.scalar(select(DecisionLog.seq).where(DecisionLog.kind == "proposal.opened"))
    assert f'id="entry-{seq}"' in page
    detail = people["anna"].get(f"/proposals/{pid}").text
    assert f'href="/log?before={seq + 1}#entry-{seq}"' in detail


def test_anonymous_must_sign_in(app, people):
    with TestClient(app, base_url=BASE) as anonymous:
        for url in ("/proposals", "/proposals/new", "/proposals/1"):
            r = anonymous.get(url, follow_redirects=False)
            assert r.status_code == 401
            assert "Please sign in first." in r.text


def test_questions_and_labels_are_escaped(db, people):
    anna = people["anna"]
    pid = open_via_web(anna, question="<script>alert(1)</script>", option_1="<b>Yes</b>")
    for url in ("/proposals", f"/proposals/{pid}", "/", "/log"):
        page = anna.get(url).text
        assert "<script>alert(1)</script>" not in page
        assert "&lt;script&gt;" in page
        assert "<b><b>Yes</b></b>" not in page


def test_message_the_proposer_link(db, log_signer, people):
    anna, ben = people["anna"], people["ben"]
    pid = open_via_web(anna)
    link = f'class="btn line sm" href="matrix:u/anna:{SERVER}?action=chat"'
    assert link in ben.get(f"/proposals/{pid}").text
    assert link in ben.get("/proposals").text
    assert link not in anna.get(f"/proposals/{pid}").text  # not to yourself
    governance.close_if_due(db, pid, signer=log_signer, now=utcnow() + timedelta(days=5))
    db.commit()
    assert link not in ben.get(f"/proposals/{pid}").text  # only while the vote is open


def test_open_or_secret_is_fixed_by_the_database(db, people):
    p = db.get(Proposal, open_via_web(people["anna"]))
    p.secret = True
    with pytest.raises(DBAPIError, match="fixed once it is opened"):
        db.commit()
    db.rollback()


def test_no_message_link_to_a_deactivated_proposer(db, people):
    anna, ben = people["anna"], people["ben"]
    pid = open_via_web(anna)
    governance.get(db, pid).creator.deactivated_at = utcnow()
    db.commit()
    assert "action=chat" not in ben.get(f"/proposals/{pid}").text


def test_chat_link_encodes_the_user_id():
    member = User(matrix_user_id=f"@a/b+c:{SERVER}")
    assert members.chat_link(member) == f"matrix:u/a%2Fb%2Bc:{SERVER}?action=chat"


def test_nav_says_votes(people):
    page = people["anna"].get("/").text
    assert 'href="/proposals"' in page
    assert ">Votes</a>" in page
