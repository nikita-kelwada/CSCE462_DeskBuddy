# XP currency and cat avatars

The existing productivity dashboard now has an XP wallet, a compact companion
card on Focus, and a Shop tab. XP is spendable currency: no levels, streaks,
happiness, rarity, accessories or furniture are implemented.

## Rewards and purchases

| Event | XP |
|---|---:|
| Successfully completed focus phase | 1 per whole focus minute |
| First completion of a task | +10 |
| Successfully completed break phase | +5 |
| Ending a focus phase before completion, including while paused | −5, floored at zero |
| Pause/resume or ending an incomplete break | 0 |
| Purchase an additional avatar | −25 |
| Equip any owned avatar | 0 |

A 25-minute completion earns 25 XP; 45 minutes earns 45. Fractional minutes are
rounded down, so a 119-second completion earns 1 XP and a sub-minute test earns
0 focus XP. Every completed break earns 5 XP, including a standalone break and
the final break of a repeated plan. Every round gets a distinct reward ID. The latest timer behavior waits for a tap
or Start break after focus, and a tap or Start focus round after a break when
more rounds remain. Waiting does not earn extra XP.
Pausing and restarting the controller preserve the phase; they do not abandon
it. Resetting an unfinished focus phase does abandon it. Resetting idle again
does not repeat the penalty.

Checking/unchecking/rechecking a task cannot earn additional rewards. Tasks have
an opaque permanent reward ID separate from their numeric ID, which SQLite can
reuse after deletion. Newly created tasks are independently eligible. Previously
completed tasks are marked claimed at migration without granting retroactive XP.
Historical completed sessions also do not grant retroactive XP.

Mochi is free, always owned, and initially equipped. Every other cat costs exactly
25 XP. Buying unlocks permanently but does not automatically equip. Equipping
is free. The API rejects insufficient funds, repeat purchases, unknown avatars
and attempts to equip unowned cats. Purchase ownership, the debit and its ledger
entry share one SQLite transaction. There is no endpoint to assign arbitrary XP.

## Actual supplied assets

The supplied source folder is `cats/XP_Rewards_Avatar`, rather than `XP_avatar`.
Only the used PNGs were copied unchanged to `assets/cats/avatars/`, so deployment
does not depend on the untracked source folders. Furniture was not used.
Batman uses the files without the ` 2` suffix; the alternate pair is not another
shop entry. The default is the current Mochi artwork, confirmed identical to
`cats/CurrentIdle+Box+Sleeping/Idle.png`. Classical has visibly different artwork
and different frame count, so it is a separate shop item.

All shop sheets have RGBA transparency and 32×32 cells in one horizontal row.
Idle runs at the existing 8 FPS and movement at 10 FPS; clips loop. Christmas
includes all fourteen supplied idle frames. Originals are not recolored, cropped
into new files or regenerated.

| Avatar | Folder under `assets/cats/avatars/` | Idle file (frames) | Movement file (frames) |
|---|---|---|---|
| Batman | `BatmanCatFree` | `IdleCatt.png` (7) | `JumpCattt.png` (13) |
| Black | `BlackCat` | `IdleCatb.png` (7) | `JumpCabt.png` (13) |
| Brown | `Brown` | `IdleCattt.png` (7) | `JumpCatttt.png` (13) |
| Classical | `Classical` | `IdleCat.png` (7) | `JumpCat.png` (13) |
| Demonic | `DemonicFree` | `IdleCatd.png` (7) | `JumpCatd.png` (13) |
| Egyptian | `EgyptCatFree` | `IdleCatb.png` (7) | `JumpCabt.png` (13) |
| Siamese | `Siamese` | `IdleCattt.png` (7) | `JumpCatttt.png` (13) |
| Three Color | `ThreeColorFree` | `IdleCatt.png` (7) | `JumpCattt.png` (13) |
| Tiger | `TigerCatFree` | `IdleCatt.png` (7) | `JumpCattt.png` (13) |
| White | `White` | `IdleCatttt.png` (7) | `JumpCattttt.png` (13) |
| Christmas | `Xmas` | `Idle2Cattt.png` (14) | `JumpCatttt.png` (13) |

Mochi retains `assets/cats/MochiFree/Idle.png` (10 frames) and the existing
`assets/cats/Siamese/JumpCatttt.png` (13 frames). Equipping replaces idle,
approach, and the static sitting pose (the first frame of that avatar's own idle
strip, just as the original sitting pose was derived from Mochi idle).

Focus books/page turns, greeting sparkles/text, break and waiting text, reactions,
XP popups and celebration confetti/bouncing are shared effects on the equipped cat.
Waiting uses that cat's idle pose. Celebration uses its idle animation when it
has no dedicated celebration sheet; it does not substitute the default cat or
box. The original distinct **box and sleeping** clips remain exceptions, available
with their original artwork. No sprite sheets are generated or recolored.

Changes apply on the next display render without restarting the controller or
altering the timer. A sleeping cat keeps the existing sleep clip until it wakes.

The Pygame display loads selected clips lazily on its main thread, preserves
64×64 normalized canvases, nearest-neighbor scaling, alpha, and visible-artwork
centering. The web previews animate the actual idle PNGs via CSS at 8 FPS; they
are not a camera stream or a mirror of the physical display.

## Database migration and implementation

The existing `data/productivity.sqlite3` is extended in place on normal startup:

- `xp_account`: single balance (nonnegative) and equipped avatar ID.
- `owned_avatars`: one unique row for each unlocked avatar, including Mochi.
- `xp_events`: unique reward/purchase identifiers, actual signed XP changes,
  reasons and timestamps. Zero-floor penalties record the actual debit.
- `tasks.reward_id`: unique opaque ID; existing tasks receive an ID in migration.
- Timer `runtime` JSON: includes the phase reward ID. Celebration checkpoints
  save a reserved upcoming-break ID so break recovery also remains idempotent.

Existing tasks, settings, session records and pairing data remain intact. Initial
XP is 0. Timer reward settlement and checkpoints commit together in the dashboard
control loop. Ledger IDs make replays harmless. SQLite savepoints provide atomic
awards and purchases, including concurrent duplicate requests. The existing
dashboard lock continues to serialize requests within the controller.

`deskbuddy/avatars.py` defines the inspected manifest; `rewards.py` owns ledger
and shop storage. `behaviors.py` only emits productivity outcome events;
`web_app.py` settles/persists them and connects shop commands to display selection.
`catmega_assets.py` and `catmega_character.py` load and apply the selected clips. No
hardware configuration, GPIO mapping, navigation, motors or safety code changes
are required. Currency is managed by the normal `web_app.py` deployment; the
standalone animation preview remains a nonpersistent visual demo.

API additions use existing token/origin/pairing protection:

```text
GET  /api/state             includes rewards.balance, equipped and avatar catalog
POST /api/avatars           {"action":"buy","avatar":"black"}
POST /api/avatars           {"action":"equip","avatar":"black"}
GET  /avatars/black/idle.png serves only manifest-listed idle sheets
```

## Verify on the Raspberry Pi

Use the existing deployment and database. Include `assets/cats/avatars/` when
copying or committing the feature. No additional packages or wiring are needed.
Stop the old controller, then start it normally:

```sh
scripts/start_deskbuddy.sh
```

1. Open the usual robot web address and pair if needed. Focus should show Mochi
   and 0 XP for an existing user being migrated for the first time.
2. Add and complete three new tasks: balance becomes 30 XP. Uncheck/recheck one;
   balance stays 30. Buy a cat in Shop: balance becomes 5. Click Equip.
3. Watch the HDMI display while it is idle: the selected idle clip changes without
   restarting. Its movement clip is used whenever the existing approach behavior
   runs; use the project's established supported-chassis motion test procedure.
   No movement is initiated by buying/equipping itself. Shared effects use that same cat; box and sleeping artwork remain the
   documented exceptions.
4. Set one focus cycle to 1 minute and a short break, then finish both phases, acknowledging the waiting break with a tap or
   **Start break**:
   receive 1 focus XP and 5 break XP. Pause/resume adds nothing. Reset another
   unfinished focus and confirm −5, with a zero floor. Restore preferred lengths.
5. Restart the controller. Balance, purchased cats and equipment should persist.
   A running timer recovers paused with the same reward identity.

Automated checks:

```sh
python3 -m unittest discover -s tests
node scripts/check_robot_ui.mjs --url http://localhost:8000
```

Run the browser check only against an isolated **simulated** controller/database;
it creates tasks, earns/spends test XP and purchases a cat. Tests cover the actual
PNG frame selection, live Pygame switching under dummy SDL, rewards/penalties,
anti-farming, repeated cycles, migration, restart/replay recovery, transaction
rollback, concurrent purchases, and UI responsiveness. Physical HDMI output on
the Pi still needs the manual check above.
