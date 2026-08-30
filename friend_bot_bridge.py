"""Compatibility bridge for uploaded Literature player.py bots.

The uploaded file must expose class Player with the same interface used by the
reference Game. This module deliberately keeps the Game-facing contract stable
while adapting LitLens's JS seat/card representation.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
from dataclasses import dataclass
from typing import Any

from utils import SET_SEG, whatSet, card2ind, ind2card, card2str

REQUIRED_METHODS = [
    "add",
    "initialProbBalance",
    "ask",
    "checkAsk",
    "askHeard",
    "processResponse",
    "callHeard",
    "giveToGame",
    "playerOut",
    "findBestNext",
]
# Number of positional arguments after self used by the reference Game.
REQUIRED_ARITY = {
    "add": 1,
    "initialProbBalance": 0,
    "ask": 0,
    "checkAsk": 3,
    "askHeard": 5,
    "processResponse": 1,
    "callHeard": 1,
    "giveToGame": 1,
    "playerOut": 1,
    "findBestNext": 0,
}

# LitLens JS seats alternate A/B: A1,B1,A2,B2,A3,B3.
# Reference Python Game IDs are grouped: A=[1,2,3], B=[4,5,6].
JS_TO_PY = {0: 1, 2: 2, 4: 3, 1: 4, 3: 5, 5: 6}
PY_TO_JS = {v: k for k, v in JS_TO_PY.items()}
TEAM_A = [1, 2, 3]
TEAM_B = [4, 5, 6]

PY_SET_TO_JS = {
    0: "SL", 1: "SH",
    2: "CL", 3: "CH",
    4: "DL", 5: "DH",
    6: "HL", 7: "HH",
}
JS_SET_TO_PY = {v: k for k, v in PY_SET_TO_JS.items()}

SUIT_TO_PY = {"S": 0, "C": 1, "D": 2, "H": 3}
PY_TO_SUIT = {v: k for k, v in SUIT_TO_PY.items()}
RANK_TO_VALUE = {"A": 1, "J": 11, "Q": 12, "K": 13}
VALUE_TO_RANK = {1: "A", 11: "J", 12: "Q", 13: "K"}

PlayerClass = None
_player_module = None
players: dict[int, Any] = {}
gameviews: dict[int, Any] = {}
own_hands: dict[int, set[str]] = {}
controlled_js: set[int] = set()
processed_events = 0
public_counts = {i: 8 for i in range(6)}
resolved_sets: dict[str, Any] = {}
out_py_ids: set[int] = set()


def js_team(js_seat: int) -> int:
    return js_seat % 2


def key_to_sv(key: str) -> tuple[int, int]:
    key = str(key).strip().upper()
    if len(key) < 2:
        raise ValueError(f"Bad card key: {key!r}")
    suit = key[-1]
    rank = key[:-1]
    if suit not in SUIT_TO_PY:
        raise ValueError(f"Bad suit in card key: {key!r}")
    value = RANK_TO_VALUE.get(rank)
    if value is None:
        value = int(rank)
    if value == 8 or not 1 <= value <= 13:
        raise ValueError(f"Invalid Literature card: {key!r}")
    return SUIT_TO_PY[suit], value


def sv_to_key(suite: int, value: int) -> str:
    rank = VALUE_TO_RANK.get(int(value), str(int(value)))
    return f"{rank}{PY_TO_SUIT[int(suite)]}"


def key_to_index(key: str) -> int:
    s, v = key_to_sv(key)
    return card2ind(s, v)


def index_to_key(index: int) -> str:
    s, v = ind2card(int(index))
    return sv_to_key(s, v)


class Card:
    def __init__(self, suite: int, value: int):
        self.val = int(value)
        self.sui = int(suite)
        self.set = whatSet(self.sui, self.val)
        self.own = None

    def SV(self):
        return self.sui, self.val

    def __str__(self):
        return card2str(self.sui, self.val)


class OpaqueHand:
    """Public hand view: exposes count but no card identities."""
    def __init__(self, count: int = 0):
        self.public_count = int(count)

    def count(self, value):
        return self.public_count if value == 1 else 52 - self.public_count if value == 0 else 0

    def __len__(self):
        return 52

    def __iter__(self):
        return iter([0] * 52)

    def __getitem__(self, item):
        if isinstance(item, slice):
            return [0] * len(range(*item.indices(52)))
        return 0


class PublicPlayer:
    def __init__(self, py_id: int, count: int = 8):
        self.id = int(py_id)
        self.hand = OpaqueHand(count)
        self.sets = [0] * 8
        self.opps = TEAM_B.copy() if self.id in TEAM_A else TEAM_A.copy()

    def set_count(self, n: int):
        self.hand.public_count = int(n)

    def add(self, card):
        # Deliberately no-op: a public proxy must never receive a hidden card.
        return None

    def giveToGame(self, index):
        return None

    def __repr__(self):
        return f"PublicPlayer({self.id})"


class GameView:
    """Per-bot public Game compatibility shim.

    getPlayer(owner_id) returns the real Player only for the observing bot itself;
    every other player is an opaque public proxy. This supports public hand counts
    without leaking the referee's hidden deal through game.getPlayer(...).hand.
    """
    def __init__(self, owner_py_id: int):
        self.owner_py_id = int(owner_py_id)
        self.ids = [1, 2, 3, 4, 5, 6]
        self.teamA = TEAM_A.copy()
        self.teamB = TEAM_B.copy()
        self.players = []
        self.lastAsk = None
        self.winner = None
        self.teamAsets = [0] * 8
        self.teamBsets = [0] * 8
        self.teamAmoves = 0
        self.teamAcorrect = 0
        self.teamBmoves = 0
        self.teamBcorrect = 0
        self.outPlayers = []
        self.sets = [0] * 8
        self.hand = [0] * 52
        self.manual = False
        self.manual_team = set()
        self._owner = None
        self._proxies = {pid: PublicPlayer(pid, 8) for pid in self.ids}

    def bind_owner(self, player):
        self._owner = player
        self._refresh_players()

    def _refresh_players(self):
        self.players = [self.getPlayer(pid) for pid in self.ids if pid not in out_py_ids]

    def getPlayer(self, py_id: int):
        py_id = int(py_id)
        if py_id == self.owner_py_id and self._owner is not None:
            return self._owner
        return self._proxies[py_id]

    def numCards(self, py_id: int):
        js = PY_TO_JS[int(py_id)]
        return int(public_counts.get(js, 0))

    def sync_public(self):
        self.teamA = [pid for pid in TEAM_A if pid not in out_py_ids]
        self.teamB = [pid for pid in TEAM_B if pid not in out_py_ids]
        for pid, proxy in self._proxies.items():
            proxy.set_count(public_counts.get(PY_TO_JS[pid], 0))
        self.teamAsets = [0] * 8
        self.teamBsets = [0] * 8
        self.sets = [0] * 8
        for js_set, info in resolved_sets.items():
            py_set = JS_SET_TO_PY.get(js_set)
            if py_set is None:
                continue
            self.sets[py_set] = 1
            winner = info.get("winner") if isinstance(info, dict) else None
            if winner == 0:
                self.teamAsets[py_set] = 1
            elif winner == 1:
                self.teamBsets[py_set] = 1
        self._refresh_players()


def _proxy_for(observer_js: int, subject_js: int):
    py_id = JS_TO_PY[int(subject_js)]
    gv = gameviews[int(observer_js)]
    return gv.getPlayer(py_id)


def _set_player_hand(player, keys: set[str]):
    vec = [0] * 52
    counts = [0] * 8
    for key in keys:
        s, v = key_to_sv(key)
        idx = card2ind(s, v)
        vec[idx] = 1
        counts[whatSet(s, v)] += 1
    try:
        player.hand[:] = vec
    except Exception:
        player.hand = vec
    try:
        player.sets[:] = counts
    except Exception:
        player.sets = counts


def _force_private_hands():
    for js, player in players.items():
        _set_player_hand(player, own_hands[js])


def _sync_gameviews():
    for gv in gameviews.values():
        gv.sync_public()


def _mark_out_if_needed(before_counts: dict[int, int]):
    newly_out = []
    for js, count in public_counts.items():
        if int(before_counts.get(js, count)) > 0 and int(count) == 0:
            newly_out.append(js)
    for out_js in newly_out:
        out_py = JS_TO_PY[out_js]
        if out_py in out_py_ids:
            continue
        out_py_ids.add(out_py)
        for observer_js, p in list(players.items()):
            if observer_js == out_js:
                continue
            try:
                p.playerOut(out_py)
            except Exception:
                # Keep compatibility tolerant: state synchronization remains authoritative.
                pass
    _sync_gameviews()


def load_player_module(path: str = "player.py") -> dict[str, Any]:
    global PlayerClass, _player_module
    importlib.invalidate_caches()
    sys.modules.pop("player", None)
    spec = importlib.util.spec_from_file_location("player", path)
    if spec is None or spec.loader is None:
        raise ImportError("Could not create module spec for player.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["player"] = module
    spec.loader.exec_module(module)
    if not hasattr(module, "Player"):
        raise TypeError("player.py must define class Player")
    cls = module.Player
    if not inspect.isclass(cls):
        raise TypeError("player.py attribute Player is not a class")
    missing = [name for name in REQUIRED_METHODS if not callable(getattr(cls, name, None))]
    constructor_sig = inspect.signature(cls)
    signature_errors = []
    try:
        constructor_sig.bind(1, [], [], None, 1)
    except TypeError as exc:
        signature_errors.append(f"Player constructor: {exc}")
    for name, argc in REQUIRED_ARITY.items():
        method = getattr(cls, name, None)
        if not callable(method):
            continue
        try:
            inspect.signature(method).bind(None, *([None] * argc))
        except TypeError as exc:
            signature_errors.append(f"{name}(): {exc}")
    sig = str(constructor_sig)
    PlayerClass = cls
    _player_module = module
    return {
        "ok": len(missing) == 0 and len(signature_errors) == 0,
        "className": cls.__name__,
        "constructor": sig,
        "requiredMethods": REQUIRED_METHODS,
        "missingMethods": missing,
        "signatureErrors": signature_errors,
        "module": getattr(module, "__name__", "player"),
    }


def reset_match():
    global players, gameviews, own_hands, controlled_js, processed_events
    global public_counts, resolved_sets, out_py_ids
    players = {}
    gameviews = {}
    own_hands = {}
    controlled_js = set()
    processed_events = 0
    public_counts = {i: 8 for i in range(6)}
    resolved_sets = {}
    out_py_ids = set()


def start_match(config: dict[str, Any]) -> dict[str, Any]:
    global controlled_js, public_counts, resolved_sets, processed_events
    if PlayerClass is None:
        raise RuntimeError("Load player.py before starting a match")
    reset_match()
    controlled_js = {int(x) for x in config.get("controlledSeats", [])}
    if not controlled_js:
        return {"ok": True, "controlledSeats": []}
    initial_hands = config.get("initialHands", {})
    counts = config.get("counts", [8] * 6)
    # Reconstruct the bot from the beginning of the match. All 3v3 seats start
    # with eight cards; current counts/claims are applied after public replay.
    public_counts = {i: 8 for i in range(6)}
    resolved_sets = {}
    strat = config.get("strategy", 1)

    for js in sorted(controlled_js):
        py_id = JS_TO_PY[js]
        team = TEAM_A if py_id in TEAM_A else TEAM_B
        opps = TEAM_B if py_id in TEAM_A else TEAM_A
        buds = [x for x in team if x != py_id]
        gv = GameView(py_id)
        gameviews[js] = gv
        p = PlayerClass(py_id, buds.copy(), opps.copy(), gv, strat)
        players[js] = p
        gv.bind_owner(p)
        keys = set(initial_hands.get(str(js), initial_hands.get(js, [])))
        own_hands[js] = keys
        for key in sorted(keys):
            s, v = key_to_sv(key)
            card = Card(s, v)
            card.own = p
            p.add(card)
        p.initialProbBalance()
        _set_player_hand(p, keys)

    _sync_gameviews()
    events = list(config.get("events", []))
    if events:
        sync({"events": events, "counts": counts, "claimed": resolved_sets})
    return {
        "ok": True,
        "controlledSeats": sorted(controlled_js),
        "players": [JS_TO_PY[js] for js in sorted(controlled_js)],
        "processedEvents": processed_events,
    }


def _apply_ask(event: dict[str, Any]):
    actor = int(event["asker"])
    target = int(event["target"])
    key = event["key"]
    success = str(event.get("outcome", "no")).lower() in ("yes", "hit", "true", "1")
    suite, value = key_to_sv(key)
    before = dict(public_counts)

    # Target's reference Game path calls checkAsk first.
    if target in players:
        target_player = players[target]
        asker_obj = _proxy_for(target, actor)
        try:
            target_player.checkAsk(asker_obj, suite, value)
        except Exception:
            # Exact private hand synchronization below is authoritative.
            pass

    # Maintain each uploaded bot's private hand without exposing anyone else's.
    if success:
        if target in own_hands:
            own_hands[target].discard(key)
        if actor in own_hands:
            own_hands[actor].add(key)
        public_counts[actor] = public_counts.get(actor, 0) + 1
        public_counts[target] = max(0, public_counts.get(target, 0) - 1)

    _force_private_hands()
    _sync_gameviews()

    # Reference Game: non-involved players hear ask; asker processes response.
    for observer, p in list(players.items()):
        asker_obj = _proxy_for(observer, actor)
        target_obj = _proxy_for(observer, target)
        if observer == actor:
            last = {
                "from": asker_obj,
                "to": target_obj,
                "suite": suite,
                "value": value,
                "success": success,
            }
            gameviews[observer].lastAsk = last
            p.processResponse(last)
        elif observer != target:
            p.askHeard(asker_obj, target_obj, suite, value, success)

    _force_private_hands()
    _mark_out_if_needed(before)


def _actual_locs_to_python(actual: list[dict[str, Any]]) -> dict[int, list[int]]:
    locs: dict[int, list[int]] = {}
    for d in actual:
        holder_js = int(d["holder"])
        py_id = JS_TO_PY[holder_js]
        locs.setdefault(py_id, []).append(key_to_index(d["key"]))
    return locs


def _apply_claim(event: dict[str, Any]):
    js_set = event["setId"]
    py_set = JS_SET_TO_PY[js_set]
    actor = int(event.get("claimer", event.get("actor", 0)))
    actual = list(event.get("actual", []))
    if len(actual) != 6:
        raise ValueError("Cannot replay a declaration without six revealed actual card locations; start a new Arena match for uploaded-bot compatibility")
    result = event.get("result", "correct")
    success = result == "correct"
    before = dict(public_counts)

    # Remove the six cards from controlled private hands, mirroring checkCall/giveToGame.
    for d in actual:
        holder = int(d["holder"])
        key = d["key"]
        if holder in players and key in own_hands[holder]:
            idx = key_to_index(key)
            try:
                players[holder].giveToGame(idx)
            except Exception:
                pass
            own_hands[holder].discard(key)
        public_counts[holder] = max(0, public_counts.get(holder, 0) - 1)

    _force_private_hands()
    actual_locs = _actual_locs_to_python(actual)
    resolved_sets[js_set] = {
        "winner": event.get("winner"),
        "result": result,
        "claimer": actor,
    }
    _sync_gameviews()

    for observer, p in list(players.items()):
        from_obj = _proxy_for(observer, actor)
        move = {
            "type": 1,
            "call": py_set,
            "locs": actual_locs,
            "from": from_obj,
            "success": success,
        }
        p.callHeard(move)

    _force_private_hands()
    _mark_out_if_needed(before)


def sync(payload: dict[str, Any]) -> dict[str, Any]:
    global processed_events, resolved_sets
    events = list(payload.get("events", []))
    # Replay only unseen public events.
    for event in events[processed_events:]:
        typ = event.get("type")
        if typ == "ask":
            _apply_ask(event)
        elif typ == "claim":
            _apply_claim(event)
        processed_events += 1

    counts = payload.get("counts")
    if counts is not None:
        for i in range(min(6, len(counts))):
            public_counts[i] = int(counts[i])
    if payload.get("claimed") is not None:
        resolved_sets = dict(payload.get("claimed", {}))
    _force_private_hands()
    _sync_gameviews()
    return {"ok": True, "processedEvents": processed_events}


def normalize_move(js_seat: int, move: Any) -> dict[str, Any]:
    if not isinstance(move, dict):
        try:
            move = dict(move)
        except Exception as exc:
            raise TypeError(f"Player.ask() must return a dict, got {type(move).__name__}") from exc
    typ = int(move.get("type", -1))
    if typ == 0:
        target_py = int(move["to"])
        if target_py not in PY_TO_JS:
            raise ValueError(f"Unknown target player id {target_py}")
        suite = int(move["suite"])
        value = int(move["value"])
        return {
            "type": "ask",
            "target": PY_TO_JS[target_py],
            "targetPy": target_py,
            "card": sv_to_key(suite, value),
            "suite": suite,
            "value": value,
            "probability": float(move.get("prob", -1)),
            "raw": _json_safe(move),
        }
    if typ == 1:
        py_set = int(move["call"])
        if py_set not in PY_SET_TO_JS:
            raise ValueError(f"Unknown set index {py_set}")
        dist = []
        raw_locs = move.get("locs", {})
        if hasattr(raw_locs, "items"):
            for pid, indexes in raw_locs.items():
                py_id = int(pid)
                if py_id not in PY_TO_JS:
                    raise ValueError(f"Unknown location player id {py_id}")
                for idx in indexes:
                    dist.append({"key": index_to_key(int(idx)), "holder": PY_TO_JS[py_id]})
        return {
            "type": "claim",
            "set": PY_SET_TO_JS[py_set],
            "setPy": py_set,
            "dist": dist,
            "raw": _json_safe(move),
        }
    raise ValueError(f"Unknown Player.ask() move type: {typ}")


def _json_safe(value):
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "id"):
        return {"playerId": int(value.id)}
    return repr(value)


def choose(js_seat: int) -> dict[str, Any]:
    js_seat = int(js_seat)
    if js_seat not in players:
        raise ValueError(f"Seat {js_seat} is not controlled by the uploaded bot")
    move = players[js_seat].ask()
    return normalize_move(js_seat, move)


def choose_next(js_seat: int, candidates: list[int]) -> dict[str, Any]:
    js_seat = int(js_seat)
    if js_seat not in players:
        raise ValueError(f"Seat {js_seat} is not controlled by the uploaded bot")
    raw = players[js_seat].findBestNext()
    try:
        py_id = int(raw)
        js_pick = PY_TO_JS[py_id]
    except Exception:
        js_pick = None
    candidates = [int(x) for x in candidates]
    valid = js_pick in candidates
    if not valid:
        js_pick = candidates[0] if candidates else None
    return {"pick": js_pick, "raw": _json_safe(raw), "valid": valid}


def diagnostics() -> dict[str, Any]:
    return {
        "loaded": PlayerClass is not None,
        "controlledSeats": sorted(controlled_js),
        "processedEvents": processed_events,
        "outPlayers": sorted(out_py_ids),
        "counts": dict(public_counts),
    }


def call_json(fn_name: str, payload_json: str = "{}") -> str:
    payload = json.loads(payload_json or "{}")
    if fn_name == "validate":
        result = load_player_module(payload.get("path", "player.py"))
    elif fn_name == "start":
        result = start_match(payload)
    elif fn_name == "sync":
        result = sync(payload)
    elif fn_name == "choose":
        result = choose(int(payload["seat"]))
    elif fn_name == "choose_next":
        result = choose_next(int(payload["seat"]), payload.get("candidates", []))
    elif fn_name == "diagnostics":
        result = diagnostics()
    elif fn_name == "reset":
        reset_match()
        result = {"ok": True}
    else:
        raise ValueError(f"Unknown bridge function {fn_name!r}")
    return json.dumps(_json_safe(result))
