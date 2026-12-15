"""Feature 7: tally replay, the verify/export routes and the offline verifier.

Votes go through the real service (app/voting/governance.py), so the chains here are the
ones the box writes. Forgeries are re-hashed and re-signed with the box's own key:
the replay must catch what hashes and signatures can't (someone with the key).
"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from tests.conftest import SERVER, VOTING, sign_in

from app.base import chain_verify, decision_log, members
from app.base.models import ConfigKV
from app.voting import governance
from app.voting.governance import ABSTAIN

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_log.py"
NORA = f"@nora:{SERVER}"


@pytest.fixture
def voting(db):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    db.commit()


@pytest.fixture
def people(db, log_signer, voting):
    def add(name, *roles):
        return members.add_member(db, f"@{name}:{SERVER}", name.title(), roles, signer=log_signer)

    p = {"ada": add("ada", "admin"), "bo": add("bo", "board"), "nora": add("nora")}
    p["ben"] = add("ben")
    db.commit()
    return p


def open_(db, signer, member, options=("Yes", "No"), secret=False):
    p = governance.open_proposal(
        db, member, "Buy a pump?", options, days=3, signer=signer, channel="web", secret=secret
    )
    db.commit()
    return p


def vote(db, signer, member, proposal, position):
    choice = ABSTAIN if position == ABSTAIN else proposal.options[position - 1].id
    governance.cast_vote(db, member, proposal.id, choice, signer=signer, channel="matrix")
    db.commit()


def close(db, signer, proposal):
    governance.close_if_due(db, proposal.id, signer=signer, now=proposal.closes_at)
    db.commit()


@pytest.fixture
def history(db, log_signer, people):
    """A closed vote (with a changed vote and an abstention) and a cancelled one."""
    first = open_(db, log_signer, people["nora"], ("Yes", "No", "Later"))
    vote(db, log_signer, people["ada"], first, 1)
    vote(db, log_signer, people["bo"], first, 2)
    vote(db, log_signer, people["bo"], first, 1)  # changed
    vote(db, log_signer, people["nora"], first, ABSTAIN)
    close(db, log_signer, first)
    second = open_(db, log_signer, people["ben"])
    vote(db, log_signer, people["ada"], second, 2)
    governance.cancel_proposal(
        db, people["bo"], second.id, "Asked twice", signer=log_signer, channel="web"
    )
    db.commit()
    return decision_log.load_entries(db), decision_log.public_keys(db)


def resign(entries: list[dict], signer, from_index: int = 0) -> list[dict]:
    """Renumber, re-link, re-hash and re-sign: a forger who holds the key."""
    prev = entries[from_index - 1]["entry_hash"] if from_index else chain_verify.GENESIS_HASH
    for seq, entry in enumerate(entries[from_index:], start=from_index + 1):
        entry["seq"], entry["prev_hash"] = seq, prev
        digest = chain_verify.entry_hash(chain_verify.entry_body(entry))
        entry["entry_hash"], entry["signature"] = digest, signer.sign(digest)
        prev = digest
    return entries


def index_of(entries, kind, nth=0):
    return [i for i, e in enumerate(entries) if e["kind"] == kind][nth]


# --- replay on real chains ------------------------------------------------------


def test_a_real_vote_history_verifies_and_is_recounted(history):
    entries, keys = history
    result = chain_verify.verify_chain(entries, keys)
    assert result.ok, result
    assert result.tallies == 1
    assert result.head_seq == len(entries)


def forge(history, signer, change):
    entries, keys = history
    forged = copy.deepcopy(entries)
    i = change(forged)
    return chain_verify.verify_chain(resign(forged, signer, i), keys), forged[i]["seq"]


def test_a_forged_outcome_is_caught_although_it_is_signed(history, log_signer):
    def flip(entries):
        i = index_of(entries, "proposal.closed")
        p = entries[i]["payload"]
        loser = next(t for t in p["tally"] if t["option_id"] != p["outcome_option_id"])
        p["outcome_option_id"], p["outcome_label"] = loser["option_id"], loser["label"]
        return i

    result, seq = forge(history, log_signer, flip)
    assert not result.ok
    assert result.failed_seq == seq
    assert "outcome" in result.reason


def swap(entries):
    i = index_of(entries, "proposal.closed")
    tally = entries[i]["payload"]["tally"]
    tally[0]["votes"], tally[1]["votes"] = tally[1]["votes"], tally[0]["votes"]
    return i


def test_moved_counts_in_an_open_vote_are_caught_vote_by_vote(history, log_signer):
    result, _ = forge(history, log_signer, swap)
    assert not result.ok
    assert "counts differ from the votes in the log" in result.reason


@pytest.fixture
def secret_history(db, log_signer, people):
    p = open_(db, log_signer, people["nora"], ("Yes", "No", "Later"), secret=True)
    for name, position in (("ada", 1), ("bo", 1), ("nora", 2)):
        vote(db, log_signer, people[name], p, position)
    close(db, log_signer, p)
    return decision_log.load_entries(db), decision_log.public_keys(db)


def test_a_secret_vote_logs_only_who_voted(secret_history):
    entries, keys = secret_history
    assert chain_verify.verify_chain(entries, keys).ok
    opened = entries[index_of(entries, "proposal.opened")]["payload"]
    assert (opened["secret"], opened["ballots"]) == (True, "secret")
    for e in entries:
        if e["kind"] == "vote.cast":
            assert "option_id" not in e["payload"]


def test_moved_counts_in_a_secret_vote_are_caught_when_they_change_the_outcome(
    secret_history, log_signer
):
    result, _ = forge(secret_history, log_signer, swap)
    assert not result.ok
    assert "outcome" in result.reason


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("changed", "secret vote, which is final"),
        ("named", "names the choice"),
        ("no_ballot", "without a ballot"),
        ("both", "open and secret at once"),
    ],
)
def test_secret_vote_records_that_do_not_add_up_are_caught(
    secret_history, log_signer, change, reason
):
    def edit(entries):
        i = index_of(entries, "vote.cast")
        cast = entries[i]
        if change == "changed":
            entries.insert(i + 1, copy.deepcopy(cast) | {"kind": "vote.changed"})
            return i + 1
        if change == "named":
            cast["payload"]["option_id"] = 1
            return i
        opened = index_of(entries, "proposal.opened")
        if change == "no_ballot":
            entries[opened]["payload"]["voters"].remove(cast["actor"])
            return opened  # re-signed from here on; it fails at the vote
        entries[opened]["payload"]["ballots"] = "open"
        return opened

    result, seq = forge(secret_history, log_signer, edit)
    assert not result.ok
    assert result.failed_seq >= seq
    assert reason in result.reason


def test_an_invented_voter_is_caught(history, log_signer):
    def stuff(entries):
        i = index_of(entries, "proposal.closed")
        p = entries[i]["payload"]
        p["tally"][0]["votes"] += 1
        p["cast"] += 1
        p["turnout"] += 1
        return i

    result, seq = forge(history, log_signer, stuff)
    assert not result.ok
    assert result.failed_seq == seq
    assert "turnout" in result.reason


def test_a_dropped_voter_is_caught(history, log_signer):
    def drop(entries):
        i = index_of(entries, "vote.cast")
        del entries[i]
        return i

    result, _ = forge(history, log_signer, drop)
    assert not result.ok
    assert "turnout" in result.reason


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("vote_after_close", "after it was closed"),
        ("vote_after_cancel", "after it was cancelled"),
        ("second_cast", "second vote.cast"),
        ("change_without_cast", "never cast"),
        ("unknown_proposal", "never opened"),
        ("other_signer", "not the voter"),
        ("unknown_option", "didn't offer"),
        ("rules_changed", "rules at the close"),
        ("rule_changed", "rules at the close"),
        ("unknown_rule", "unknown required share"),
        ("opened_twice", "opened a second time"),
        ("malformed", "malformed"),
    ],
)
def test_vote_records_that_do_not_add_up_are_caught(history, log_signer, change, reason):
    def edit(entries):
        cast = entries[index_of(entries, "vote.cast")]
        closed = index_of(entries, "proposal.closed")
        if change == "vote_after_close":
            entries.insert(closed + 1, copy.deepcopy(cast) | {"kind": "vote.changed"})
            return closed + 1
        if change == "vote_after_cancel":
            i = index_of(entries, "proposal.cancelled")
            late = copy.deepcopy(entries[index_of(entries, "vote.cast", 3)])
            entries.insert(i + 1, late | {"kind": "vote.changed"})
            return i + 1
        if change == "second_cast":
            entries.insert(closed, copy.deepcopy(cast))
            return closed
        if change == "change_without_cast":
            entries[index_of(entries, "vote.cast")]["kind"] = "vote.changed"
            return index_of(entries, "vote.changed")
        if change == "unknown_proposal":
            entries[closed]["payload"]["proposal_id"] = 999
            return closed
        if change == "other_signer":
            cast["actor"] = cast["actor"] + 1
            return index_of(entries, "vote.cast")
        if change == "unknown_option":
            entries[closed]["payload"]["tally"][0]["option_id"] = 999
            return closed
        if change == "rules_changed":
            entries[closed]["payload"]["threshold_pct"] = 75
            return closed
        if change == "rule_changed":
            entries[closed]["payload"]["required_share"] = "unanimous"
            return closed
        if change == "unknown_rule":
            opened = index_of(entries, "proposal.opened")
            entries[opened]["payload"]["required_share"] = "most"
            return opened
        if change == "opened_twice":
            opened = copy.deepcopy(entries[index_of(entries, "proposal.opened")])
            entries.insert(closed, opened)
            return closed
        del entries[closed]["payload"]["tally"]
        return closed

    result, seq = forge(history, log_signer, edit)
    assert not result.ok
    assert result.failed_seq == seq
    assert reason in result.reason


def older_vote(db, signer, people, threshold_pct, choices):
    """A vote as the box logged it before the four rules: decided by a number."""
    voters = [people[name] for name in ("ada", "bo", "ben")]
    labels = {1: "Yes", 2: "No"}
    decision_log.append(db, signer, "proposal.opened", {
        "proposal_id": 1, "vote_type": "rules", "question": "Paint it?", "why": "",
        "options": [{"option_id": o, "position": o, "label": label} for o, label in labels.items()],
        "amount": None, "currency": None, "has_amount": False, "results": "live",
        "ballots": "secret", "opens_at": "2026-11-01T10:00:00Z",
        "closes_at": "2026-11-04T22:59:00Z", "quorum_pct": None,
        "threshold_pct": threshold_pct, "channel": "web",
    }, people["nora"].id)  # fmt: skip
    for member in voters:
        decision_log.append(db, signer, "vote.cast", {
            "proposal_id": 1, "question": "Paint it?", "member_id": member.id,
            "matrix_user_id": member.matrix_user_id, "channel": "web",
        }, member.id)  # fmt: skip
    counts = {o: sum(1 for c in choices if c == o) for o in labels}
    result = chain_verify.tally(counts, 4, None, Decimal(str(threshold_pct)))
    decision_log.append(db, signer, "proposal.closed", {
        "proposal_id": 1, "question": "Paint it?", "trigger": "window_ended",
        "tally": [{"option_id": o, "label": labels[o], "votes": n} for o, n in counts.items()],
        "cast": result.cast, "abstained": 0, "turnout": 3, "eligible": 4,
        "quorum_pct": None, "threshold_pct": threshold_pct, "quorum_met": True,
        "outcome": result.outcome, "result": "passed" if result.decided else "rejected",
        "outcome_option_id": result.option_id, "outcome_label": labels.get(result.option_id),
    })  # fmt: skip
    db.commit()
    return result


def test_older_votes_are_recounted_by_their_own_number(db, log_signer, people, tmp_path):
    # Under "more than 66.67 %", 2 of 3 was not enough; the four rules don't change that.
    result = older_vote(db, log_signer, people, 66.67, (1, 1, 2))
    assert result.outcome == "below_threshold"
    check = decision_log.verify_db(db)
    assert (check.ok, check.tallies) == (True, 1)
    entries, keys = decision_log.load_entries(db), decision_log.public_keys(db)
    log, pub = tmp_path / "log.jsonl", tmp_path / "keys.json"
    log.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    pub.write_text(json.dumps(keys), encoding="utf-8")
    run = [sys.executable, "-I", str(SCRIPT), str(log), "--pubkeys", str(pub)]
    offline = subprocess.run(run, capture_output=True, text=True, cwd=tmp_path)  # noqa: S603  # nosec B603
    assert offline.returncode == 0, offline.stdout + offline.stderr
    # Claiming the old vote decided "Yes" is caught, by the old number.
    forged = copy.deepcopy(entries)
    closed = forged[-1]["payload"]
    closed.update(outcome="decided", result="passed", outcome_option_id=1, outcome_label="Yes")
    assert "doesn't follow" in chain_verify.verify_chain(resign(forged, log_signer), keys).reason


@pytest.mark.parametrize(("rule", "choices", "outcome"), [
    ("two_thirds", (1, 1, 2), "decided"),
    ("unanimous", (1, 1, 1), "decided"),
    ("unanimous", (1, 1, 2), "below_threshold"),
])  # fmt: skip
def test_votes_by_a_rule_are_recounted_by_it(db, log_signer, people, rule, choices, outcome):
    p = governance.open_proposal(
        db, people["nora"], "Paint it?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web", required_share=rule,
    )  # fmt: skip
    db.commit()
    for name, choice in zip(("ada", "bo", "ben"), choices, strict=True):
        vote(db, log_signer, people[name], p, choice)
    close(db, log_signer, p)
    assert decision_log.load_entries(db)[-1]["payload"]["outcome"] == outcome
    check = decision_log.verify_db(db)
    assert (check.ok, check.tallies) == (True, 1)


def test_a_member_deactivated_after_voting_still_counts(db, log_signer, people):
    """Who may vote is fixed when the vote opens; a cast ballot stays cast."""
    p = open_(db, log_signer, people["nora"])
    vote(db, log_signer, people["ada"], p, 1)
    vote(db, log_signer, people["ben"], p, 2)
    members.deactivate(db, people["ben"], people["ada"].id, signer=log_signer, channel="web")
    db.commit()
    close(db, log_signer, p)
    closed = decision_log.load_entries(db)[-1]["payload"]
    assert (closed["turnout"], closed["eligible"]) == (2, 4)
    assert decision_log.verify_db(db).ok


def test_replay_can_be_left_out_for_the_chain_alone(history, log_signer):
    entries, keys = history
    forged = copy.deepcopy(entries)
    i = index_of(forged, "proposal.closed")
    forged[i]["payload"]["outcome"] = "tie"
    resign(forged, log_signer, i)
    assert chain_verify.verify_chain(forged, keys, replay=False).ok
    assert not chain_verify.verify_chain(forged, keys).ok


def test_the_verifier_needs_only_the_standard_library_and_cryptography():
    code = (
        "import sys, importlib.util as u;"
        f"s = u.spec_from_file_location('cv', {str(ROOT / 'app' / 'base' / 'chain_verify.py')!r});"
        "m = u.module_from_spec(s); sys.modules['cv'] = m; s.loader.exec_module(m);"
        "bad = sorted(n for n in sys.modules if n.split('.')[0] in "
        "('app', 'sqlalchemy', 'fastapi', 'pydantic'));"
        "print(','.join(bad))"
    )
    out = subprocess.run(  # noqa: S603  # nosec B603
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == ""


# --- routes ---------------------------------------------------------------------


def as_member(client, fake_matrix, user_id=NORA):
    fake_matrix.user_id = user_id
    assert sign_in(client, fake_matrix).status_code == 303
    return client


def test_verify_route_reports_the_chain_and_the_recount(client, fake_matrix, history):
    entries, _ = history
    body = as_member(client, fake_matrix).get("/api/log/verify").json()
    assert body["ok"] is True
    assert body["entries"] == len(entries)
    assert body["head_hash"] == entries[-1]["entry_hash"]
    assert body["tallies_recounted"] == 1
    assert body["failed_seq"] is None


def test_verify_button_swaps_in_the_result(client, fake_matrix, history):
    as_member(client, fake_matrix)
    page = client.get("/log").text
    assert 'hx-get="/api/log/verify"' in page
    assert 'href="/api/log/export"' in page
    assert 'href="/api/log/keys"' in page
    fragment = client.get("/api/log/verify", headers={"HX-Request": "true"})
    assert fragment.status_code == 200
    assert 'id="verification"' in fragment.text
    assert "results of all 1 closed votes were recounted" in fragment.text
    assert "<html" not in fragment.text


def load_script():
    spec = importlib.util.spec_from_file_location("verify_log", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_export_and_offline_verify_round_trip(client, fake_matrix, history, tmp_path):
    verify_log = load_script()
    entries, keys = history
    as_member(client, fake_matrix)
    export = client.get("/api/log/export")
    assert export.status_code == 200
    assert "attachment" in export.headers["content-disposition"]
    assert [json.loads(line) for line in export.text.splitlines()] == entries
    assert client.get("/api/log/keys").json() == keys
    log, pub = tmp_path / "log.jsonl", tmp_path / "keys.json"
    log.write_text(export.text, encoding="utf-8")
    pub.write_text(json.dumps(keys), encoding="utf-8")
    head = f"{entries[-1]['seq']}:{entries[-1]['entry_hash']}"
    assert verify_log.main([str(log), "--pubkeys", str(pub), "--anchor", head]) == 0

    lines = export.text.splitlines()
    i = index_of(entries, "proposal.closed")
    tampered = json.loads(lines[i])
    tampered["payload"]["result"] = "rejected"
    lines[i] = json.dumps(tampered)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_log.main([str(log), "--pubkeys", str(pub)]) == 1


def test_offline_verifier_runs_standalone(history, tmp_path):
    entries, keys = history
    log, pub = tmp_path / "log.jsonl", tmp_path / "keys.json"
    log.write_text("".join(json.dumps(e) + "\n" for e in entries[:-1]), encoding="utf-8")
    pub.write_text(json.dumps(keys), encoding="utf-8")
    run = [sys.executable, "-I", str(SCRIPT), str(log), "--pubkeys", str(pub)]
    ok = subprocess.run(run, capture_output=True, text=True, cwd=tmp_path)  # noqa: S603  # nosec B603
    assert ok.returncode == 0, ok.stderr
    assert "OK:" in ok.stdout
    assert "1 vote results recounted" in ok.stdout
    # A truncated log passes alone, but not against an anchor it no longer holds.
    later = f"--anchor={entries[-1]['seq']}:{entries[-1]['entry_hash']}"
    broken = subprocess.run([*run, later], capture_output=True, text=True, cwd=tmp_path)  # noqa: S603  # nosec B603
    assert broken.returncode == 1
    assert f"BROKEN at entry {entries[-1]['seq']}" in broken.stdout
    unreadable = subprocess.run(  # noqa: S603  # nosec B603
        [sys.executable, "-I", str(SCRIPT), str(tmp_path / "none"), "--pubkeys", str(pub)],
        capture_output=True,
        text=True,
    )
    assert unreadable.returncode == 2
