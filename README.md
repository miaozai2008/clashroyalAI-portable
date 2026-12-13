# clashroyalAI-portable

**English** · [简体中文](README.zh-CN.md)

Connect your own Clash Royale AI to **Null’s Royale 16.635.1**. A read-only Android process collects battle state, a Python policy chooses an action, and an in-game component submits it. The same reader then checks what changed on the battlefield.

The reference integration runs a [cr-rl-public](https://github.com/Superbaaaaber/cr-rl-public) PPO policy on the CPU. You can log decisions without playing, or let the policy play matches you start manually. To use a different AI, [adapt the policy layer](#using-your-own-ai) and keep the reader and action checks.

> **Source release.** Game APKs, model weights and signing keys are excluded. A fresh clone is enough to inspect the interface. Running the reference integration requires additional [local files](#local-files-and-compatibility). This project targets one Null’s Royale build. Official Supercell servers are unsupported.

## What the AI can observe

The reader samples a full frame roughly every **250 ms** (five game ticks). In one multi-match session, 4,577 intervals between consecutive full frames within the same reader generation averaged **245 ms**. This measures data collection. Inference, submission and confirmation have separate timings.

| Input | Available information |
| --- | --- |
| Your cards | Deck, four hand slots, next card, cycle order and current elixir |
| Evolutions and heroes | Equipped forms, Evolution charge progress, active skill source, availability, cost, charges and cooldown |
| Public battlefield | Troops, buildings, towers, projectiles and area effects, with entity IDs, ownership, positions and health where available |
| Movement and status | Displacement between adjacent ticks, remaining deployment time, shields, buffs and special tower progress |
| Opponent estimates | Visible plays, revealed Evolutions and heroes, likely card rotation, and elixir estimated from regeneration, visible spending, skill effects and Elixir Collectors |
| Match lifecycle | Player seat, battle clock, crowns and the native end-of-match result when available |

The reader never collects the opponent’s private hand, deck or elixir. Brief effects can fall between samples, so estimates can drift. The reference model uses a subset of the frame fields. For example, the reader retains shield values and tower reload progress even though the checkpoint has no dedicated inputs for them.

## How actions are checked

- **Player detection.** The reader checks the mode, local seat and opening clock together. The AI waits in the lobby, during replays and while spectating. If the first frame arrives at tick 90 or later, it waits for the next match.
- **Card placement.** The policy selects a hand slot, a grid cell and an optional offset within the cell. The native channel preserves that offset at 1,000 coordinate units per tile. It rechecks the card, form, cost and available elixir before submission.
- **Hero skills.** The registry covers 18 hero forms and 8 direct heroes with untargeted skills. When several copies coexist, only the most recently deployed copy bound to the controller may activate. Older copies remain visible. Live validation varies by card.
- **Confirmation.** A successful `native_ack` means the client accepted the request. A separate `confirmed` event requires matching hand and cycle rotation for a card, plus the expected Evolution or hero deployment evidence where applicable. Skills require a charge change on the same source or a recognized transformation.
- **Match boundaries.** Only one action can await confirmation. Uncertain submissions are never retried automatically. After a normal result or confirmed departure, the runner clears the old session and waits for another manually started match. An unexpected battle change or a large clock rollback may stop the runner.

For an example, a recorded Mortar play requested world coordinates `(15500, 19500)` at tick 206. The client accepted it at tick 207. At tick 231 the reader saw the building at those coordinates and verified the card rotation and Evolution charge. See the [validation record](docs/evidence/independent-training.json).

## Using your own AI

The integration boundary is a structured `Frame` in and a list of `ActionV1` decisions out. The current runner constructs the reference policy directly, so replacing it requires a small amount of integration code.

1. Inspect [the frame decoder](app/native_frames.py) and [action contract](app/contracts.py). A policy can wait, play a card or activate a skill. Keep unknown fields distinct from zero.
2. Use [CrRlPolicy](app/cr_rl_adapter.py) as an example. [Observer](app/observe_online.py) creates a policy per match, forwards public combat events and consumes `decision.decoded.actions` from `step(frame)`. Adapt the model loader and [preflight checks](app/preflight.py) to your model’s format and identity.
3. Start in observation mode and review the recorded decisions. Keep [the executor](app/execution.py) and [native driver](native_channel/training.py) responsible for freshness, match identity, submission and confirmation.

## Local files and compatibility

| Component | Tested configuration |
| --- | --- |
| Host | Windows x64, Python 3.12 x64, CPU inference |
| Emulator | MuMu, Android 12 x86_64 with ARM64 translation, root and ADB enabled, no Play Store |
| Game | Null’s Royale 16.635.1, package `nullsroyale.rel.free` |
| Reference weights | `models/ppo_step724051358.pt` |
| Execution | Locally prepared, signed `game/training.apk` with the independent native channel |

**Original, unmodified APK SHA-256**

```text
528e99e3f9e006d07e0ea442579a3712cd0e5c33f9811275bf8afe3d3fa352ac
```

This identifies the input used to build the tested package. The [version profile](profiles/nulls-16.635.1.json) separately pins the **prepared** APK, engine, reader and checkpoint. You can compile the native library against the original APK. The current signing workflow still needs the verified launcher from a prepared APK and the matching signing material. The source tree and original APK alone cannot reproduce the signed package.

Other game versions, emulators and physical ARM64 devices have not been validated. Changing a hash alone does not establish compatibility.

## Running a complete local setup

These steps assume you have the local artifacts above, the matching reader, static tables and ADB. `Setup.cmd` installs Python dependencies and performs an offline check. It does not download the missing game or weights.

1. Run [Setup.cmd](Setup.cmd). Set `device.serial` in the generated `config.json` to your emulator’s ADB address. See [config.example.json](config.example.json).
2. If the matching prepared package is already installed, skip installation. Otherwise review [the deployment guide](docs/DEPLOYMENT.md) and use [Install-Game.ps1](tools/Install-Game.ps1) on the configured device. The installer does not uninstall the app or clear data.
3. Open the game manually and stay in the lobby. Run [Check-Device.cmd](Check-Device.cmd) for a read-only check. Choose one mode below, wait for it to connect, then enter the Training Camp manually.

| Entry point | Behavior |
| --- | --- |
| [Observe-Online-AI.cmd](Observe-Online-AI.cmd) | Collect frames and log policy decisions without submitting actions |
| [Start-Online-AI.cmd](Start-Online-AI.cmd) | Submit and verify actions across manually started matches |
| [Stop-Online-AI.cmd](Stop-Online-AI.cmd) | Request a stop. Ctrl+C also works in the runner window. |

**Stop the AI before switching to another battle mode.** Player detection distinguishes participants from viewers, but cannot reliably identify every Training Camp match. The runner never navigates menus or starts matchmaking.

Logs under `runs/` include decisions, acknowledgments, redacted frames, raw reader samples and match summaries. For a local installation, run these checks without connecting to the emulator.

```powershell
.\.venv\Scripts\python.exe -I -B -X utf8 .\run.py --check
# With development dependencies installed
.\.venv\Scripts\python.exe -B -m pytest -q
```

## Technical documentation

Detailed guides are available in Simplified Chinese.

[Deployment](docs/DEPLOYMENT.md) · [Development](docs/DEVELOPMENT.md) · [State reader](docs/CLASHMASTER_READER_MIGRATION.md) · [Native channel](docs/INDEPENDENT_CHANNEL.md) · [Heroes](docs/HERO_IMPLEMENTATION.md) · [Evolutions](docs/OWN_EVOLUTION.md) · [Known issues](docs/KNOWN_ISSUES.md) · [Validation](VALIDATION.json)

## Credits and license

- [ClashMaster](https://github.com/rajerthat1/ClashMaster) by Raj Kashyap — state reader adaptations, game-step support and static tables.
- [cr-rl-public](https://github.com/Superbaaaaber/cr-rl-public) by zhangjianingmartin — reference policy, model architecture and feature extraction.
- [RoyaleViser](https://github.com/RoyaleGym/RoyaleViser) by RoyaleGym contributors — frame representation and card mappings.
- [RoyaleBot](https://github.com/RoyaleGym/RoyaleBot) informed early integration research. The current runtime uses an independent execution channel.

Original contributions are licensed under [Apache-2.0](LICENSE). Third-party components retain their own terms. See [NOTICE](NOTICE) for attribution and upstream revisions. The license grants no rights to game assets, trademarks or separately obtained weights.

This independent project is unaffiliated with Supercell. We encourage non-commercial research and ask users to avoid official servers. These are project preferences, not additional license conditions. Keep local deployment and development exports private because they can include the game and weights.
