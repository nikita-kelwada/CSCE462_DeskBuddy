# DeskBuddy report GIFs

Captured from the current `CatMegaCharacter` renderer and supplied sprites. These are software-rendered state demonstrations, not recordings from the physical robot.

All GIFs are 800×480, loop indefinitely, use a black background like the HDMI display, and have no audio. Captured at 20 FPS with nearest-neighbor pixel rendering and a fixed palette per GIF. Countdown GIFs loop a short excerpt; they do not represent a complete session.

The free default uses Mochi idle, Siamese approach, and the original sleep/box exceptions. Files 19–31 show equipped Black examples. Shared books, text, waiting and celebration effects stay on the equipped cat; sitting uses its first idle frame.

| File | Seconds | What it shows |
|---|---:|---|
| [01_idle.gif](01_idle.gif) | 5 | Default Mochi ambient idle. |
| [02_greeting.gif](02_greeting.gif) | 2 | Hi! bubble, sparkles and greeting bounce. |
| [03_focus.gif](03_focus.gif) | 5 | Focus countdown and the existing page-turning book. |
| [04_focus_paused.gif](04_focus_paused.gif) | 5 | Frozen countdown; cat and book continue animating. |
| [05_approaching.gif](05_approaching.gif) | 3.9 | Default approach uses the existing Siamese jump loop. |
| [06_celebration.gif](06_celebration.gif) | 3 | Focus completion: the equipped cat with bounce, confetti and stars. |
| [07_break_waiting_for_tap.gif](07_break_waiting_for_tap.gif) | 3 | Break time! cue before the user starts the break. |
| [08_break_running.gif](08_break_running.gif) | 4 | Stretch/rest bubble and running break countdown. |
| [09_waiting_for_next_focus.gif](09_waiting_for_next_focus.gif) | 4 | Completed break waiting for the next-round tap; current display retains its rest bubble. |
| [10_waiting_for_person.gif](10_waiting_for_person.gif) | 3 | Equipped idle cat, floating question mark and waiting bubble. |
| [11_sleeping.gif](11_sleeping.gif) | 4 | Original sleeping cat and Z marks. |
| [12_phone_reminder.gif](12_phone_reminder.gif) | 3 | Still there? notice over the focus scene; no real phone input is used. |
| [13_task_reward_10_xp.gif](13_task_reward_10_xp.gif) | 3 | The actual +10 XP task popup over the idle cat. |
| [14_focus_reward_25_xp.gif](14_focus_reward_25_xp.gif) | 3 | Example +25 XP popup for a completed 25-minute focus, with celebration. |
| [15_break_reward_5_xp.gif](15_break_reward_5_xp.gif) | 3 | Example +5 XP popup on break completion while waiting for the next focus. |
| [16_happy_tap.gif](16_happy_tap.gif) | 2 | Happy tap: floating hearts and a small bounce. |
| [17_excited_tap.gif](17_excited_tap.gif) | 2 | Excited tap: orbiting stars and a bounce. |
| [18_wake_surprise.gif](18_wake_surprise.gif) | 2 | Wake reaction: greeting, exclamation mark and hop. |
| [19_equipped_black_idle.gif](19_equipped_black_idle.gif) | 5 | Actual purchased Black avatar idle clip. |
| [20_equipped_black_approaching.gif](20_equipped_black_approaching.gif) | 3.9 | Actual purchased Black avatar approach clip. |
| [21_equipped_black_focus.gif](21_equipped_black_focus.gif) | 5 | Focus book/page turning and countdown on the equipped Black cat. |
| [22_equipped_black_paused.gif](22_equipped_black_paused.gif) | 5 | Paused focus with the cat/book still animated on the equipped Black cat. |
| [23_equipped_black_greeting.gif](23_equipped_black_greeting.gif) | 2 | Greeting text and sparkles on the equipped Black cat. |
| [24_equipped_black_celebration.gif](24_equipped_black_celebration.gif) | 3 | Confetti, stars, completion text and bounce on the equipped Black cat. |
| [25_equipped_black_break_wait.gif](25_equipped_black_break_wait.gif) | 3 | Waiting-break cue on the equipped Black cat. |
| [26_equipped_black_break.gif](26_equipped_black_break.gif) | 4 | Running-break text/countdown on the equipped Black cat. |
| [27_equipped_black_waiting.gif](27_equipped_black_waiting.gif) | 3 | Waiting text and question mark on the equipped Black cat. |
| [28_equipped_black_notice.gif](28_equipped_black_notice.gif) | 3 | Phone-reminder notice over the focus book on the equipped Black cat. |
| [29_equipped_black_task_xp.gif](29_equipped_black_task_xp.gif) | 3 | Task +10 XP popup on the equipped Black cat. |
| [30_equipped_black_focus_xp.gif](30_equipped_black_focus_xp.gif) | 3 | Focus +25 XP celebration popup on the equipped Black cat. |
| [31_equipped_black_break_xp.gif](31_equipped_black_break_xp.gif) | 3 | Break +5 XP popup on the equipped Black cat. |

## Current display limitations captured faithfully

- The waiting-break display still says “double tap to stop.” This is outdated visual wording: the current software starts a waiting break on a tap or the web Start break button. The export retains the actual renderer text.
- Waiting for the next focus currently uses the normal rest bubble, without a dedicated “start next focus” screen label. The web UI supplies that instruction.
- Distinct box and sleeping poses retain original artwork. Sitting, waiting and celebration use the equipped cat.
- Phone detection, XP values and reactions are simulated inputs for these GIFs. Exporting does not add XP to the real database or operate sensors/motors.
- GIFs animate in browsers and presentation software that supports them; printed reports and many PDF exports show only a single frame.
