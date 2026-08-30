# Uploading a Friend Bot

LitLens 3v3 Arena can load a friend's Python strategy directly from the UI.

## File format

Upload exactly one file named `player.py`.

It must define:

```python
class Player:
    ...
```

The implementation is completely up to the bot author, but the interface must remain compatible with the reference `Game`.

### Constructor

```python
Player(id, buds, opps, game, strat)
```

### Required methods

```python
add(card)
initialProbBalance()
ask()
checkAsk(asker, suite, value)
askHeard(asker, target, suite, value, success)
processResponse(lastAsk)
callHeard(move)
giveToGame(card_index)
playerOut(player_id)
findBestNext()
```

LitLens validates the method names and call signatures before enabling the bot.

## Main strategy method

`ask()` is the main decision entry point. It must return the same move dictionaries expected by the reference Game.

Normal ask:

```python
{
    "type": 0,
    "to": 5,
    "suite": 0,
    "value": 12,
    "prob": 0.63,
}
```

Declaration:

```python
{
    "type": 1,
    "call": 1,
    "locs": {
        1: [0, 8],
        2: [9, 10],
        3: [11, 12],
    },
}
```

## Runtime

The bot runs locally in the browser using Pyodide inside a Web Worker. The worker keeps Python computation off the main UI thread.

The first upload on a device downloads the Python/WebAssembly runtime from the Pyodide CDN. After a successful validation, LitLens keeps the uploaded source in that browser's local storage so it can be reused on later visits from the same browser.

Only upload Python code you trust. The worker isolates the bot from the page DOM, but browser Python can still use web/network APIs.

## Compatibility shim

`utils.py` is bundled with LitLens using the same suit, card-index and `SET_SEG` representation as the reference files.

LitLens maps its visual seat order:

```text
A1 B1 A2 B2 A3 B3
```

to the Python reference IDs:

```text
1  4  2  5  3  6
```

The compatibility Game view exposes public hand counts and the bot's own private hand while avoiding exposing the referee truth hand through `game.getPlayer(opponent).hand`.

## Arena usage

1. Open **3v3 Arena**.
2. Upload and validate `player.py`.
3. Set either team's controller to **Uploaded Friend Bot**.
4. Enter the full referee deal.
5. Start the match.
6. Use **Run friend move**, **Auto until handoff**, or **Auto 10 bot actions** when both sides are automated.

Every returned move, bot-reported probability, runtime, stdout/stderr, referee result, and turn transition is added to the audit log.
