# ClimbX League bot

Telegram bot for the climbing league at École Polytechnique. Students can register with their `@polytechnique.edu` email, view routes with personal progress badges, submit **video proof** of ascents, manage their profile, and view the live leaderboard. Routesetters manage routes and admins review submissions and profile modification requests.

## Features

- **Clean Message Substitution, Paged Role Menus & Step-by-Step Navigation**:
  - Interactive GUI buttons and slash commands are both active at all times (GUI shown by default on `/start` and `/menu`).
  - **Single-Message Substitution**: Clicking inline buttons edits the current bot screen in place (including clicking navigation buttons on confirmation receipts), while slash commands and wizard inputs remove the previous temporary bot prompt to keep chat history clean. Media review cards (videos/photos) are always preserved.
  - **Paged Role Menus**: Instead of flooding the chat with multiple menu messages, `/start` and `/menu` display a single interactive menu with page tabs for every role view you can access:
    - **👤 Unregistered Menu** (unregistered users: register, browse routes & challenges, leaderboard, role, rules, commands)
    - **🧗 Climber Menu** (registered climbers, without the Register option)
    - **🔧 Routesetter Menu** (routesetters & admins — Page 2 tab)
    - **🛡️ Admin Menu** (admins — Page 3 tab)
  - **Step-by-Step Back & Universal Cancel**: Multi-step wizards (`/register`, `/editprofile`, `/addroute`, `/editroute`, `/addchallenge`, `/editchallenge`, `/submit`, `/submitchallenge`, and `/routesetters`) include `⬅️ Back` buttons to revisit previous steps without losing entered progress, and every cancellable prompt provides an inline `Cancel ❌` button alongside `/cancel`.
  - Terminal bot messages (including `/cancel`) include a `📋 Open Menu` button so users can return to their active menu page with one tap.

- **Unregistered & Climber Flow**:
  - `/register`: Register full name, optional leaderboard username (can be skipped to display full name), optional climbing level & Arkose app profile link, and `@polytechnique.edu` email address, with a confirmation summary warning that full name and email cannot be freely modified afterwards.
  - `/profile [user]` (or `/me`) & `/profiles`: View personal rank, username, full name, climbing level, Arkose profile link, duo membership, 4-day consistency streak & multi-route bonuses, completed tops, zones, completed challenges, pending submissions, and role badge, or visit other climbers' profiles (climbers and routesetters see public fields; admins see all fields).
  - `/editprofile`: Edit profile fields (username, climbing level, Arkose link, and per-field **Privacy Settings** apply immediately; modifying full name or email submits an approval request to admins).
  - `/routes [category]` & `/route [route_id]`: Browse active routes grouped by location category (`Arkose`, `ENSTA gym`, `Pan`, `Outdoors`), full route details, pictures, and personal status (`✅ Completed`, `🔶 Zone`, `⏳ Pending review`).
  - `/challenges` & `/challenge [challenge_id]`: Browse active challenges, descriptions, points, pictures, and personal status (`✅ Completed`, `⏳ Pending review`).
  - `/duos`, `/duo [duo_id]`, `/createduo [name]`, `/joinduo <duo_id>`, `/leaveduo`: Browse duos (teams of 2 climbers with `Open 1/2` / `Full 2/2` status), inspect duo details, create a duo, request to join an open duo (approved by the creator), or leave a duo (with automatic deletion warning if leaving as the sole member). Both members earn a weekly bonus (`+15 pts` each) when both register at least one approved climb in the same week.
  - **4-Day Periods, Streak & Multi-Route Volume Bonuses**:
    - **Consistency Streak Counter**: Increases by `1` for every 4-day period in which a climber submits at least one approved climb, awarding `counter × 10` bonus points on each increase without resetting on rest periods.
    - **Multi-Route Volume Bonus**: Awarded at the end of each 4-day period (`2%` for 2 climbs, `4%` for 3 climbs, `5%` of the 4 most valuable climbs for 4+ climbs).
  - `/submit [route_id]` & `/withdraw <route_id>`: Submit video proof for a route or withdraw a pending submission.
  - `/submitchallenge [challenge_id]` & `/withdrawchallenge <challenge_id>`: Submit **video, photo, or no visual proof** (still requires admin approval) for a challenge or withdraw a pending submission.
  - `/submitholiday` & `/withdrawholiday`: When **Holiday Mode** is active, submit a video or photo proving a holiday climb (`+20 pts`, awarded at most once per climber).
  - `/leaderboard`: View live standings (routes + challenges + 4-day streak & volume bonuses + weekly duo bonuses + holiday points + admin adjustments) with podium medals (`🥇, 🥈, 🥉`), tie-breaking, and personal rank summary.
  - `/role`, `/rules` (or `/points`), `/commands`, `/cancel`: Check active role, full competition & bonus rules, role-filtered commands, or cancel an active action.

- **Routesetter Flow (Promoted In-Bot via `/routesetters`, & `ADMIN_IDS`)**:
  - `/addroute` & `/editroute [route_id]`: Create and edit routes (category, name, points, active duration with 20-day default or Permanent, optional zone points, pictures, active/inactive status; records who added the route; admins can permanently delete routes).
  - `/addchallenge` & `/editchallenge [challenge_id]`: Create and edit challenges (name, optional description, points, optional pictures, activate/deactivate; admins can also permanently delete challenges).
  - `/routes all [category]` & `/challenges all`: View all routes or challenges including inactive ones.

- **Admin Moderation, Role Management & Audit Logs (`ADMIN_IDS`)**:
  - **Unified Pending Submission Review GUI**: `/pending` (and `⏳ Pending` in Admin Menu) provides a paginated interactive review queue across route, challenge, and holiday submissions with clickable buttons, `▶️ Review Next Pending`, `🔄 Refresh`, and post-review `⏭️ Next Pending` navigation.
  - **Submission Commands**: `/submissions`, `/submission <id>`, `/approve`, `/zone`, `/reject`, `/reopen`, `/challengesubmissions`, `/challengesubmission <id>`, `/approvechallenge`, `/rejectchallenge`, `/reopenchallenge`, `/approveholiday`, `/rejectholiday`.
  - **Point Adjustments & Holiday Mode**: `/adjustpoints [user] [+delta|-delta] [reason]` (and `➕/➖ Adjust Points` in Admin Menu) to add or subtract points for a participant; `/holidaymode [on|off|toggle|points <pts>]` (and `🏖️ Holiday Mode` in Admin Menu) to pause the normal league during school holidays and enable holiday climb submissions.
  - **Routesetter Role Management**: `/routesetters` (interactive GUI), `/addroutesetter <telegram_id>`, and `/removeroutesetter <telegram_id>` (managed exclusively in-bot via SQLite).
  - **Audit Logging**: `/logs [all|climber|routesetter|admin|<telegram_id>]` (and `📜 Logs` in Admin Menu) provides a filterable, paginated history of climber, routesetter, and admin actions with CSV export.
  - **Profile Requests, Export & Broadcast**: `/profilerequests`, `/approvereq`, `/rejectreq`, `/export` (standings CSV including challenges & bonuses), and `/broadcast <message>`.

## Setup

1. Create a bot with [BotFather](https://t.me/BotFather).
2. Install dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and configure `TELEGRAM_BOT_TOKEN` and `ADMIN_IDS`:
   ```bash
   cp .env.example .env
   ```
4. Start the bot:
   ```bash
   python bot.py
   ```
