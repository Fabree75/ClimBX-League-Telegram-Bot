"""Role-separated GUI menus, /rules, /commands, /role, profile, leaderboard, routesetter management, logs, export, and broadcast."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import sqlite3
from typing import Any, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import RetryAfter
from telegram.ext import ContextTypes, ConversationHandler

from common import (
    ADDROUTESETTER_INPUT,
    ADJUSTPOINTS_DELTA,
    ADJUSTPOINTS_REASON,
    ADJUSTPOINTS_USER,
    GUI_PROMPT_INPUT,
    MAX_TELEGRAM_MESSAGE_LENGTH,
    ROUTE_CATEGORIES,
    _admin_ids,
    _build_menu_page,
    _can_manage_routes,
    _clear_conversation_data,
    _compute_competition_ranks,
    _is_admin,
    _is_registered,
    _is_routesetter,
    _log_action,
    _menu_button_markup,
    _nav_markup,
    _nav_row,
    _parse_positive_int,
    _render_screen,
    _sanitize_single_line,
    _send_role_menus,
    _store,
    _with_menu_button,
)
from handlers.challenges import (
    _start_interactive_addchallenge,
    all_challenge_submissions_cmd,
    challenge_info_cmd,
    challenges_cmd,
    perform_withdraw_challenge,
    prompt_open_challenges_for_submit,
    start_editchallenge_picker,
    view_challenge_submission_cmd,
)
from handlers.duos import (
    create_duo_entry,
    duo_info_cmd,
    duos_cmd,
    leave_duo_entry,
)
from handlers.registration import editprofile_start, register_start, regrequests_cmd
from handlers.routes import (
    _start_interactive_addroute,
    route_info,
    routes,
    start_editroute_picker,
)
from handlers.submissions import (
    all_submissions_cmd,
    pending,
    perform_withdraw,
    perform_withdraw_holiday,
    prompt_open_routes_for_submit,
    send_pending_holiday_review_card,
    submit_holiday_start,
    view_submission,
)

LOGGER = logging.getLogger(__name__)

LOGS_PAGE_SIZE = 10


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send welcome overview and role-separated GUI menus."""
    if not update.effective_message:
        return
    is_admin = _is_admin(update)
    is_setter = _is_routesetter(update, context)
    is_registered = _is_registered(update, context)

    if is_registered:
        text = (
            "🧗 Welcome to the ClimbX League at École Polytechnique!\n\n"
            "You can interact using either the GUI buttons below or slash commands at any time:\n"
            "• /profile & /editprofile - View or update your climber profile\n"
            "• /routes & /route <id> - Browse climbing routes & pictures\n"
            "• /challenges & /challenge <id> - Browse climbing challenges\n"
            "• /submit <id> & /submitchallenge <id> - Submit proof for routes or challenges\n"
            "• /withdraw <id> & /withdrawchallenge <id> - Withdraw a pending submission\n"
            "• /leaderboard - View the live standings\n"
            "• /role - Check your role & permissions\n"
            "• /rules & /commands - Competition rules & full command list\n"
            "• /menu - Open the interactive GUI menus"
        )
        if is_admin:
            text += "\n\n🛡️ You have Admin rights (use the page tabs below to switch between Climber, Routesetter, and Admin menus)."
        elif is_setter:
            text += "\n\n🔧 You have Routesetter rights (use the page tabs below to switch between Climber and Routesetter menus)."
    else:
        text = (
            "🧗 Welcome to the ClimbX League at École Polytechnique!\n\n"
            "You are currently browsing as an Unregistered user. Register to unlock full Climber features!\n"
            "Available actions using the GUI buttons below or slash commands:\n"
            "• /register - Join the league (@polytechnique.edu email)\n"
            "• /routes & /route <id> - Browse climbing routes & pictures\n"
            "• /challenges & /challenge <id> - Browse climbing challenges\n"
            "• /leaderboard - View the live standings\n"
            "• /role - Check your role & permissions\n"
            "• /rules & /commands - Competition rules & available command list\n"
            "• /menu - Open the interactive GUI menu"
        )
        if is_admin:
            text += (
                "\n\n🛡️ You have Admin rights (use the page tabs below to switch between Guest, Routesetter, and Admin menus). "
                "Use /register if you also want to compete as a climber."
            )
        elif is_setter:
            text += (
                "\n\n🔧 You have Routesetter rights (use the page tabs below to switch between Guest and Routesetter menus). "
                "Use /register if you also want to compete as a climber."
            )

    _header, primary_markup, _idx = _build_menu_page(update, context, page=0)
    await _render_screen(
        update,
        context,
        text,
        reply_markup=primary_markup,
        track=True,
        force_new=True,
    )


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display the paged role-based GUI menu."""
    if not update.effective_message:
        return
    await _send_role_menus(update.effective_message, update, context, page=0, force_new=True)


async def rules_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display league explanations, participation guide, scoring, bonuses, duos, holiday mode, and proof rules."""
    if not update.effective_message:
        return
    store = _store(context)
    streak_base = store.get_streak_base_points()
    duo_bonus = store.get_duo_weekly_bonus_points()
    holiday_pts = store.get_holiday_climb_points()
    holiday_active = store.is_holiday_mode()
    holiday_banner = (
        "🏖️ <b>HOLIDAY MODE IS CURRENTLY ACTIVE!</b>\n"
        "Normal route/challenge submissions and 4-day period bonuses are paused. "
        f"Use /submitholiday to send a photo or video of any holiday climb for <b>+{holiday_pts} pts</b> (once per climber)!\n\n"
        if holiday_active
        else ""
    )
    text = (
        f"{holiday_banner}"
        "🧗 <b>ClimbX League Rules, Points &amp; Bonuses Guide</b>\n\n"
        "<b>How to Participate:</b>\n"
        "1. Register once with /register using your <code>@polytechnique.edu</code> email (username, level &amp; Arkose link are optional).\n"
        "2. Browse routes (/routes), bonus challenges (/challenges), and 2-climber teams (/duos).\n"
        "3. Inspect full details &amp; pictures with <code>/route &lt;id&gt;</code>, <code>/challenge &lt;id&gt;</code>, or <code>/duo &lt;id&gt;</code>.\n"
        "4. Submit proof with <code>/submit &lt;route_id&gt;</code> (video) or <code>/submitchallenge &lt;challenge_id&gt;</code> (video, photo, or without visual proof).\n"
        "5. Approved climbs &amp; bonuses update /leaderboard!\n\n"
        "<b>Scoring, Partial (Zone) Points &amp; Challenges:</b>\n"
        "• <b>Top</b>: Awards full route points.\n"
        "• <b>Zone</b>: Routes worth 2+ pts may have a Zone hold awarding partial points (upgraded to full points if you later top the route).\n"
        "• <b>Challenges</b>: Special tasks awarding bonus points once approved.\n\n"
        "<b>4-Day Periods &amp; Consistency Streak Counter:</b>\n"
        "• Every <b>4 days</b> from league start is a new period. Submitting at least one approved route climb in a period increases your counter by <code>1</code>.\n"
        f"• Counter increase <code>k</code> awards <code>k × {streak_base}</code> bonus pts (<code>+{streak_base}</code>, <code>+{2 * streak_base}</code>, <code>+{3 * streak_base}</code>, …). Rest periods do not reset your counter!\n\n"
        "<b>4-Day Multi-Route Volume Bonus (Awarded at Period End):</b>\n"
        "• <b>1 climb</b>: No bonus | <b>2 climbs</b>: <b>2%</b> of sum | <b>3 climbs</b>: <b>4%</b> of sum | <b>4+ climbs</b>: <b>5%</b> of your <b>4 most valuable</b> climbs in that period.\n\n"
        "<b>Duos (Teams of 2) &amp; Weekly Bonus:</b>\n"
        "• Create a duo (/createduo), browse (/duos, <code>/duo &lt;id&gt;</code>), request to join an open 1/2 duo (/joinduo; full 2/2 duos block requests), or leave (/leaveduo; leaving as sole member deletes the duo).\n"
        f"• <b>Weekly Duo Bonus</b>: Both members earn <b>+{duo_bonus} pts each</b> whenever both register at least 1 approved climb in the same week (resets weekly).\n\n"
        "<b>Holiday Mode:</b>\n"
        f"• When active, normal submissions, challenges, 4-day periods &amp; bonuses pause. Send a holiday climb video or photo via /submitholiday for <b>+{holiday_pts} pts</b> (once per climber).\n\n"
        "<b>Video Proof Requirements (Routes):</b>\n"
        "• <b>Start</b>: Controlled start with both hands on start holds.\n"
        "• <b>Ascent</b>: Use only allowed holds (no off-route dabs).\n"
        "• <b>Finish</b>: Match both hands on top hold for 2s (or control Zone hold).\n"
        "• <b>Format</b>: Routes require video (photos are not accepted). Challenges accept videos, photos, or no visual proof.\n\n"
        "<b>Profiles &amp; Privacy:</b>\n"
        "• Use /editprofile to update username, climbing level, Arkose link &amp; <b>Privacy Settings</b> (name/email changes require admin approval). Visit others via /profiles or <code>/profile &lt;user&gt;</code>.\n\n"
        "💡 <i>Use /commands to see all slash commands for your role.</i>"
    )
    await _render_screen(
        update,
        context,
        text,
        parse_mode="HTML",
        reply_markup=_menu_button_markup(),
    )


def _get_allowed_commands_pages(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> list[tuple[str, str, str]]:
    """Return ordered list of (key, tab_label, body_html) command pages the user is allowed to see."""
    pages: list[tuple[str, str, str]] = []
    if _is_registered(update, context):
        pages.append(
            (
                "climber",
                "🧗 Climber",
                "<b>🧗 Climber Commands:</b>\n"
                "• /menu - Open the interactive GUI menus\n"
                "• <code>/profile [user]</code> &amp; /profiles - View your profile or visit other climbers' public profiles\n"
                "• /editprofile - Edit your username, level, Arkose link, privacy settings, or request name/email change\n"
                "• <code>/routes [category]</code> - List active routes and your status (✅/🔶/⏳)\n"
                "• <code>/route [route_id]</code> - View full route info &amp; pictures\n"
                "• /challenges - List active challenges and your status (✅/⏳)\n"
                "• <code>/challenge [challenge_id]</code> - View full challenge info &amp; pictures\n"
                "• /duos &amp; <code>/duo [duo_id]</code> - Browse duos &amp; view duo details\n"
                "• <code>/createduo [name]</code>, <code>/joinduo &lt;duo_id&gt;</code>, /leaveduo - Create, request to join, or leave a duo\n"
                "• <code>/submit [route_id]</code> - Submit video proof for a route\n"
                "• <code>/submitchallenge [challenge_id]</code> - Submit a challenge (video, photo, or without proof)\n"
                "• /submitholiday &amp; /withdrawholiday - Submit or withdraw holiday climb proof during Holiday Mode\n"
                "• <code>/withdraw &lt;route_id&gt;</code> - Cancel a pending route submission\n"
                "• <code>/withdrawchallenge &lt;challenge_id&gt;</code> - Cancel a pending challenge submission\n"
                "• /leaderboard - View competition rankings\n"
                "• /role - View your current role &amp; permissions\n"
                "• /rules &amp; /points - View competition rules, points &amp; bonus dynamics\n"
                "• /commands - View this command reference\n"
                "• /cancel - Cancel an ongoing action",
            )
        )
    else:
        pages.append(
            (
                "unregistered",
                "👤 Guest",
                "<b>👤 Unregistered Commands:</b>\n"
                "• /menu - Open the interactive GUI menu\n"
                "• /register - Register with your @polytechnique.edu email to unlock Climber features\n"
                "• <code>/routes [category]</code> - Browse active climbing routes\n"
                "• <code>/route [route_id]</code> - View full route info &amp; pictures\n"
                "• /challenges - Browse active climbing challenges\n"
                "• <code>/challenge [challenge_id]</code> - View full challenge info &amp; pictures\n"
                "• /leaderboard - View competition rankings\n"
                "• /role - View your current role &amp; permissions\n"
                "• /rules - View competition rules &amp; proof requirements\n"
                "• /commands - View this command reference\n"
                "• /cancel - Cancel an ongoing action",
            )
        )
    if _can_manage_routes(update, context):
        pages.append(
            (
                "routesetter",
                "🔧 Routesetter",
                "<b>🔧 Routesetter Commands:</b>\n"
                "• <code>/addroute</code> - Guided route creation (category, name, points, active duration, zone, pictures)\n"
                "• <code>/addroute &lt;name&gt; &lt;points&gt; [category]</code> - Quick route publish (20-day default; attach photo optionally)\n"
                "• <code>/editroute [route_id]</code> - Edit route fields, active time, pictures, or active status\n"
                "• <code>/routes all [category]</code> - View all routes (including inactive)\n"
                "• <code>/addchallenge</code> - Guided challenge creation (name, description, points, pictures)\n"
                "• <code>/addchallenge &lt;name&gt; &lt;points&gt;</code> - Quick challenge publish\n"
                "• <code>/editchallenge [challenge_id]</code> - Edit challenge fields, pictures, or active status\n"
                "• <code>/challenges all</code> - View all challenges (including inactive)",
            )
        )
    if _is_admin(update):
        pages.append(
            (
                "admin",
                "🛡️ Admin",
                "<b>🛡️ Admin Commands:</b>\n"
                "• /pending - Interactive review GUI for pending route, challenge &amp; holiday submissions\n"
                "• <code>/submissions [all|pending|approved|zone|rejected]</code> - List route submissions\n"
                "• <code>/submission &lt;id&gt;</code> - View route submission &amp; inline review buttons\n"
                "• <code>/approve &lt;id&gt;</code> / <code>/zone &lt;id&gt;</code> / <code>/reject &lt;id&gt; [reason]</code> / <code>/reopen &lt;id&gt;</code>\n"
                "• <code>/challengesubmissions [all|pending|approved|rejected]</code> - List challenge submissions\n"
                "• <code>/challengesubmission &lt;id&gt;</code> - View challenge submission &amp; inline review buttons\n"
                "• <code>/approvechallenge &lt;id&gt;</code> / <code>/rejectchallenge &lt;id&gt; [reason]</code> / <code>/reopenchallenge &lt;id&gt;</code>\n"
                "• <code>/approveholiday &lt;id&gt;</code> / <code>/rejectholiday &lt;id&gt; [reason]</code> - Review holiday climb submissions\n"
                "• <code>/adjustpoints [user_id] [+delta|-delta] [reason]</code> - Add or subtract points for a participant\n"
                "• <code>/holidaymode [on|off|points &lt;pts&gt;]</code> - Activate or deactivate Holiday Mode\n"
                "• /routesetters, <code>/addroutesetter &lt;id&gt;</code>, <code>/removeroutesetter &lt;id&gt;</code> - Manage routesetter roles\n"
                "• <code>/logs [all|climber|routesetter|admin|user_id]</code> - View audit logs of past actions\n"
                "• /profilerequests, <code>/approvereq &lt;id&gt;</code>, <code>/rejectreq &lt;id&gt; [reason]</code>\n"
                "• /export - Export standings as CSV\n"
                "• <code>/broadcast &lt;message&gt;</code> - Send an announcement to all registered climbers",
            )
        )
    return pages


def _build_commands_page(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    page: int = 0,
) -> tuple[str, InlineKeyboardMarkup, int]:
    """Build (html_text, InlineKeyboardMarkup, clamped_page) for paged /commands."""
    pages = _get_allowed_commands_pages(update, context)
    page_idx = max(0, min(int(page), len(pages) - 1))
    _key, _tab, body = pages[page_idx]
    rows: list[list[InlineKeyboardButton]] = []
    if len(pages) > 1:
        text = f"⌨️ <b>ClimbX League Commands (Page {page_idx + 1}/{len(pages)})</b>\n\n{body}"
        rows.append(
            [
                InlineKeyboardButton(
                    f"• {tab} •" if i == page_idx else tab,
                    callback_data=f"gui:commands:{i}",
                )
                for i, (_k, tab, _b) in enumerate(pages)
            ]
        )
    else:
        text = f"⌨️ <b>ClimbX League Commands</b>\n\n{body}"
    rows.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
    return text, InlineKeyboardMarkup(rows), page_idx


async def _send_commands_page(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    page: int = 0,
) -> None:
    text, markup, _idx = _build_commands_page(update, context, page=page)
    await _render_screen(
        update,
        context,
        text,
        parse_mode="HTML",
        reply_markup=markup,
    )


async def commands_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display paged role-filtered slash commands (/commands)."""
    if not update.effective_message:
        return
    await _send_commands_page(update, context, page=0)


async def role_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Report the caller's role(s) (Unregistered, Climber, Routesetter, Admin) and permissions (/role)."""
    if not update.effective_message:
        return
    user_id = update.effective_user.id if update.effective_user else None
    id_line = f" (Telegram ID: {user_id})" if user_id is not None else ""
    categories_str = ", ".join(ROUTE_CATEGORIES)
    is_registered = _is_registered(update, context)

    if _is_admin(update):
        climber_note = (
            "You have full Admin, Routesetter, and Climber rights in ClimbX League."
            if is_registered
            else "You have Admin and Routesetter rights in ClimbX League. "
            "(You are not registered as a climber yet — use /register if you also want to compete.)"
        )
        await _render_screen(
            update,
            context,
            f"🛡️ Role: Admin{id_line}\n"
            f"{climber_note}\n\n"
            "Your capabilities include:\n"
            "• Routesetter tools: /addroute, /editroute (including delete), /routes all, /addchallenge, /editchallenge (including delete), /challenges all\n"
            "• Submission moderation: /pending, /submissions, /submission <id>, /approve, /zone, /reject, /reopen, "
            "/challengesubmissions, /challengesubmission <id>, /approvechallenge, /rejectchallenge, /reopenchallenge\n"
            "• Role & audit management: /routesetters, /addroutesetter, /removeroutesetter, /logs\n"
            "• Profile moderation: /profilerequests, /approvereq <id>, /rejectreq <id> [reason]\n"
            "• League operations: /export (CSV standings) and /broadcast <message>\n\n"
            f"Route categories: {categories_str}",
            reply_markup=_menu_button_markup(),
        )
        return

    if _is_routesetter(update, context):
        climber_note = (
            "You have Routesetter and Climber rights in ClimbX League (no admin moderation rights)."
            if is_registered
            else "You have Routesetter rights in ClimbX League (no admin moderation rights). "
            "(You are not registered as a climber yet — use /register if you also want to compete.)"
        )
        await _render_screen(
            update,
            context,
            f"🔧 Role: Routesetter{id_line}\n"
            f"{climber_note}\n\n"
            "Your routesetter capabilities include:\n"
            "• Manage routes: /addroute, /editroute [route_id], /routes all [category]\n"
            "• Manage challenges: /addchallenge, /editchallenge [challenge_id] (edit & activate/deactivate), /challenges all\n\n"
            f"Route categories: {categories_str}",
            reply_markup=_menu_button_markup(),
        )
        return

    if is_registered:
        await _render_screen(
            update,
            context,
            f"🧗 Role: Climber{id_line}\n"
            "You are a registered climber. You can view your profile with /profile, edit it with /editprofile, "
            "browse routes (/routes, /route) and challenges (/challenges, /challenge), submit proofs (/submit, /submitchallenge), "
            "and view /leaderboard.\n"
            "Ask a league organizer if you need routesetter or admin rights.",
            reply_markup=_menu_button_markup(),
        )
        return

    await _render_screen(
        update,
        context,
        f"👤 Role: Unregistered{id_line}\n"
        "You are not registered in ClimbX League yet.\n\n"
        "You can currently:\n"
        "• Join the league with /register (unlocks Climber features: /profile, /editprofile, /submit, /submitchallenge, /withdraw)\n"
        "• Browse routes (/routes, /route) & challenges (/challenges, /challenge), view /leaderboard, read /rules, and check /commands",
        reply_markup=_with_menu_button(
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("📝 Register", callback_data="gui:cmd:register")]]
            )
        ),
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel any active multi-step conversation."""
    _clear_conversation_data(context)
    if update.effective_message:
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
    return ConversationHandler.END


async def cancel_idle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Respond cleanly when /cancel is used outside an active conversation."""
    _clear_conversation_data(context)
    if update.effective_message:
        await _render_screen(
            update,
            context,
            "No active action to cancel.",
            reply_markup=_menu_button_markup(),
        )


def _format_Visited_profile_text(
    info: dict[str, Any], *, viewer_is_admin: bool = False, is_target_admin: bool = False, is_target_setter: bool = False
) -> str:
    pub_name = bool(info.get("pub_full_name", True))
    pub_email = bool(info.get("pub_email", False))
    pub_level = bool(info.get("pub_level", True))
    pub_arkose = bool(info.get("pub_arkose", True))
    pub_history = bool(info.get("pub_history", True))

    def _priv_tag(is_pub: bool) -> str:
        return "" if is_pub else " [🔒 Private]"

    header_name = (
        info["full_name"]
        if (viewer_is_admin or pub_name)
        else (f"@{info['username']}" if info["username"] else f"Climber #{info['telegram_id']}")
    )
    lines = [f"🧗 Climber Profile: {header_name}"]

    if viewer_is_admin or pub_name:
        lines.append(f"Full Name: {info['full_name']}{_priv_tag(pub_name) if viewer_is_admin else ''}")
    else:
        lines.append("Full Name: 🔒 Private")

    username_line = (
        f"Username: @{info['username']}"
        if info["username"]
        else "Username: Not set"
    )
    lines.append(username_line)

    if is_target_admin:
        lines.append("Role: 🛡️ Admin")
    elif is_target_setter:
        lines.append("Role: 🔧 Routesetter")

    if viewer_is_admin or pub_email:
        lines.append(f"Email: {info['email']}{_priv_tag(pub_email) if viewer_is_admin else ''}")
    else:
        lines.append("Email: 🔒 Private")

    if viewer_is_admin or pub_level:
        lvl_str = info.get("level") or "Not set"
        lines.append(f"Climbing Level: {lvl_str}{_priv_tag(pub_level) if viewer_is_admin else ''}")
    else:
        lines.append("Climbing Level: 🔒 Private")

    if viewer_is_admin or pub_arkose:
        ark_str = info.get("arkose_link") or "Not set"
        lines.append(f"Arkose Profile: {ark_str}{_priv_tag(pub_arkose) if viewer_is_admin else ''}")
    else:
        lines.append("Arkose Profile: 🔒 Private")

    top_word = "top" if info["tops"] == 1 else "tops"
    zone_suffix = f", {info['zones']} zone" if info.get("zones", 0) > 0 else ""
    chal_count = int(info.get("challenges", 0))
    chal_word = "challenge" if chal_count == 1 else "challenges"
    chal_suffix = f", {chal_count} {chal_word}" if chal_count > 0 else ""

    lines.extend(
        [
            f"Rank: #{info['rank']} of {info['total_students']}",
            f"Score: {info['points']} pts ({info['tops']} {top_word}{zone_suffix}{chal_suffix})",
        ]
    )

    if viewer_is_admin or pub_history:
        hist_tag = _priv_tag(pub_history) if viewer_is_admin else ""
        bonuses = info.get("bonuses", {})
        duo = info.get("duo")
        if duo is not None:
            lines.append(f"Duo: #{duo.id} {duo.name} ({duo.member_count}/2){hist_tag}")
        streak_cnt = int(bonuses.get("streak_counter", 0))
        streak_pts = int(bonuses.get("streak_bonus_points", 0))
        p_word = "period" if streak_cnt == 1 else "periods"
        lines.append(
            f"🔥 4-Day Consistency Streak: {streak_cnt} {p_word} (+{streak_pts} pts){hist_tag}"
        )
        vol_pts = int(bonuses.get("volume_bonus_points", 0))
        if vol_pts > 0:
            lines.append(f"📈 4-Day Multi-Route Volume Bonus: +{vol_pts} pts")
        duo_pts = int(bonuses.get("duo_bonus_points", 0))
        if duo_pts > 0:
            lines.append(f"👥 Weekly Duo Bonus: +{duo_pts} pts")
        hol_pts = int(bonuses.get("holiday_points", 0))
        if hol_pts > 0:
            lines.append(f"🏖️ Holiday Climb Bonus: +{hol_pts} pts")
        adj_pts = int(bonuses.get("adjustment_points", 0))
        if adj_pts != 0:
            sign = "+" if adj_pts > 0 else ""
            lines.append(f"⚖️ Admin Point Adjustments: {sign}{adj_pts} pts")

        if info["approved_routes"]:
            lines.append(f"\n✅ Completed Routes:{hist_tag}")
            for r in info["approved_routes"]:
                lines.append(f"• #{r['id']} {r['name']} ({r['points']} pts)")
        if info.get("zone_routes"):
            lines.append("\n🔶 Zone Routes (Partial Points):")
            for r in info["zone_routes"]:
                lines.append(f"• #{r['id']} {r['name']} ({r['points']} pts)")
        if info.get("approved_challenges"):
            lines.append("\n🎯 Completed Challenges:")
            for c in info["approved_challenges"]:
                lines.append(f"• #{c['id']} {c['name']} ({c['points']} pts)")
    else:
        lines.append("Climbing History & Duo: 🔒 Private")

    return "\n".join(lines)


async def _send_visited_profile(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    target_id: int,
) -> None:
    store = _store(context)
    info = store.get_student_profile(target_id)
    if not info:
        await _render_screen(
            update,
            context,
            f"Climber #{target_id} not found.",
            reply_markup=_menu_button_markup(),
        )
        return
    viewer_is_admin = _is_admin(update)
    is_target_admin = target_id in _admin_ids()
    is_target_setter = store.is_routesetter(target_id)
    text = _format_Visited_profile_text(
        info,
        viewer_is_admin=viewer_is_admin,
        is_target_admin=is_target_admin,
        is_target_setter=is_target_setter,
    )
    markup = _with_menu_button(
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("👥 All Climber Profiles", callback_data="gui:cmd:profiles")]]
        )
    )
    await _render_screen(update, context, text, reply_markup=markup)


async def profiles_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display a directory of registered climbers to visit their profiles (/profiles)."""
    if not update.effective_message:
        return
    store = _store(context)
    if context.args:
        query_str = " ".join(context.args)
        found = store.find_student(query_str)
        if found is None:
            await _render_screen(
                update,
                context,
                f"No registered climber found matching '{query_str}'.",
                reply_markup=_menu_button_markup(),
            )
            return
        await _send_visited_profile(update, context, int(found["telegram_id"]))
        return

    ranked = _compute_competition_ranks(store.leaderboard_detailed())
    if not ranked:
        await _render_screen(
            update,
            context,
            "No registered climbers yet.",
            reply_markup=_menu_button_markup(),
        )
        return

    kb: list[list[InlineKeyboardButton]] = []
    for rank, row in ranked[:25]:
        tid = int(row["telegram_id"])
        display_name = str(row["username"])
        pts = int(row["points"])
        kb.append(
            [
                InlineKeyboardButton(
                    f"👤 #{rank} {display_name} ({pts} pts)"[:56],
                    callback_data=f"profile:view:{tid}",
                )
            ]
        )
    kb.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
    await _render_screen(
        update,
        context,
        "👥 Select a climber below to visit their profile (or use /profile <username_or_id>):",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def profile_view_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle profile:view:<telegram_id> button clicks."""
    query = update.callback_query
    if not query:
        return
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "profile" or parts[1] != "view":
        await query.answer("Invalid profile selection.", show_alert=True)
        return
    target_id = _parse_positive_int(parts[2])
    if target_id is None:
        await query.answer("Invalid climber ID.", show_alert=True)
        return
    await query.answer()
    await _send_visited_profile(update, context, target_id)


async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the caller's climber profile (or another climber's profile when /profile <target> is passed)."""
    if not update.effective_user or not update.effective_message:
        return
    store = _store(context)
    if context.args:
        query_str = " ".join(context.args)
        found = store.find_student(query_str)
        if found is None:
            await _render_screen(
                update,
                context,
                f"No registered climber found matching '{query_str}'.",
                reply_markup=_menu_button_markup(),
            )
            return
        target_id = int(found["telegram_id"])
        if target_id != update.effective_user.id:
            await _send_visited_profile(update, context, target_id)
            return

    is_admin = _is_admin(update)
    is_setter = _is_routesetter(update, context)
    info = store.get_student_profile(update.effective_user.id)
    if not info:
        register_markup = _with_menu_button(
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("📝 Register", callback_data="gui:cmd:register")]]
            )
        )
        if is_admin:
            await _render_screen(
                update,
                context,
                "🛡️ Role: Admin (use /role to view admin & routesetter capabilities).\n\n"
                "You are not registered as a climber yet. Use /register if you also want to join the league!",
                reply_markup=register_markup,
            )
        elif is_setter:
            await _render_screen(
                update,
                context,
                "🔧 Role: Routesetter (use /role to view routesetter capabilities).\n\n"
                "You are not registered as a climber yet. Use /register if you also want to join the league!",
                reply_markup=register_markup,
            )
        else:
            await _render_screen(
                update,
                context,
                "You are not registered yet. Use /register to join the league!",
                reply_markup=register_markup,
            )
        return

    top_word = "top" if info["tops"] == 1 else "tops"
    zone_suffix = f", {info['zones']} zone" if info.get("zones", 0) > 0 else ""
    chal_count = int(info.get("challenges", 0))
    chal_word = "challenge" if chal_count == 1 else "challenges"
    chal_suffix = f", {chal_count} {chal_word}" if chal_count > 0 else ""
    username_line = (
        f"Username: @{info['username']}"
        if info["username"]
        else "Username: Not set (showing full name on leaderboard)"
    )
    lines = [
        f"🧗 Climber Profile: {info['full_name']}",
        username_line,
    ]
    if is_admin:
        lines.append("Role: 🛡️ Admin")
    elif is_setter:
        lines.append("Role: 🔧 Routesetter")
    lines.append(f"Email: {info['email']}")
    if info.get("level"):
        lines.append(f"Climbing Level: {info['level']}")
    if info.get("arkose_link"):
        lines.append(f"Arkose Profile: {info['arkose_link']}")
    duo = info.get("duo")
    if duo is not None:
        lines.append(
            f"Duo: #{duo.id} {duo.name} ({', '.join(duo.member_names)})"
        )
    lines.extend(
        [
            f"Rank: #{info['rank']} of {info['total_students']}",
            f"Score: {info['points']} pts ({info['tops']} {top_word}{zone_suffix}{chal_suffix})",
        ]
    )

    bonuses = info.get("bonuses", {})
    streak_cnt = int(bonuses.get("streak_counter", 0))
    streak_pts = int(bonuses.get("streak_bonus_points", 0))
    p_word = "period" if streak_cnt == 1 else "periods"
    lines.append(
        f"🔥 4-Day Consistency Streak: {streak_cnt} {p_word} (+{streak_pts} pts)"
    )
    vol_pts = int(bonuses.get("volume_bonus_points", 0))
    pending_vol = int(bonuses.get("active_period_pending_volume_bonus", 0))
    if vol_pts > 0 or pending_vol > 0:
        pend_note = f" (+{pending_vol} pts pending end of current 4-day period)" if pending_vol > 0 else ""
        lines.append(f"📈 4-Day Multi-Route Volume Bonus: +{vol_pts} pts{pend_note}")
    duo_pts = int(bonuses.get("duo_bonus_points", 0))
    if duo_pts > 0 or duo is not None:
        lines.append(f"👥 Weekly Duo Bonus: +{duo_pts} pts ({bonuses.get('duo_weeks_completed', 0)} weeks)")
    hol_pts = int(bonuses.get("holiday_points", 0))
    if hol_pts > 0:
        lines.append(f"🏖️ Holiday Climb Bonus: +{hol_pts} pts")
    adj_pts = int(bonuses.get("adjustment_points", 0))
    if adj_pts != 0:
        sign = "+" if adj_pts > 0 else ""
        lines.append(f"⚖️ Admin Point Adjustments: {sign}{adj_pts} pts")

    if info["approved_routes"]:
        lines.append("\n✅ Completed Routes:")
        for r in info["approved_routes"]:
            lines.append(f"• #{r['id']} {r['name']} ({r['points']} pts)")
    elif not info.get("zone_routes") and not info.get("approved_challenges"):
        lines.append("\nNo completed routes yet. Check /routes and /submit!")

    if info.get("zone_routes"):
        lines.append("\n🔶 Zone Routes (Partial Points):")
        for r in info["zone_routes"]:
            lines.append(f"• #{r['id']} {r['name']} ({r['points']} pts)")

    if info.get("approved_challenges"):
        lines.append("\n🎯 Completed Challenges:")
        for c in info["approved_challenges"]:
            lines.append(f"• #{c['id']} {c['name']} ({c['points']} pts)")

    if info["pending_routes"]:
        lines.append("\n⏳ Pending Route Reviews:")
        for r in info["pending_routes"]:
            lines.append(f"• #{r['route_id']} {r['name']} ({r['points']} pts)")

    if info.get("pending_challenges"):
        lines.append("\n⏳ Pending Challenge Reviews:")
        for c in info["pending_challenges"]:
            lines.append(f"• #{c['challenge_id']} {c['name']} ({c['points']} pts)")

    if info.get("pending_holiday"):
        lines.append("\n⏳ Pending Holiday Climb Review: Submitted")

    lines.append("\nTip: Use /editprofile or tap Edit Profile below to modify your profile.")
    profile_markup = _with_menu_button(
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("✏️ Edit Profile", callback_data="gui:cmd:editprofile")]]
        )
    )
    await _render_screen(
        update,
        context,
        "\n".join(lines),
        reply_markup=profile_markup,
    )


async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display the competition standings using climber usernames (or full names if unset)."""
    if not update.effective_message:
        return
    store = _store(context)
    rows = store.leaderboard_detailed()
    if not rows:
        await _render_screen(
            update, context, "No scores yet.", reply_markup=_menu_button_markup()
        )
        return

    medals = {1: "🥇 ", 2: "🥈 ", 3: "🥉 "}
    lines = []
    caller_id = update.effective_user.id if update.effective_user else None
    caller_summary = None
    ranked = _compute_competition_ranks(rows)

    for rank, row in ranked:
        prefix = medals.get(rank, "")
        display_name = str(row["username"])
        points = int(row["points"])
        tops = int(row["tops"])
        zones = int(row["zones"]) if "zones" in row.keys() else 0
        challenges = int(row["challenges"]) if "challenges" in row.keys() else 0
        top_word = "top" if tops == 1 else "tops"
        zone_part = f", {zones} zone" if zones > 0 else ""
        chal_word = "challenge" if challenges == 1 else "challenges"
        chal_part = f", {challenges} {chal_word}" if challenges > 0 else ""
        lines.append(
            f"{prefix}{rank}. {display_name} - {points} pts ({tops} {top_word}{zone_part}{chal_part})"
        )
        if caller_id is not None and int(row["telegram_id"]) == caller_id:
            caller_summary = (
                f"\nYour rank: #{rank} of {len(rows)} ({points} pts, {tops} {top_word}{zone_part}{chal_part})"
            )

    if caller_summary:
        lines.append(caller_summary)

    await _render_screen(
        update,
        context,
        "\n".join(lines),
        reply_markup=_menu_button_markup(),
    )


async def export_results(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Generate and upload the CSV league standings for admins."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return

    await _render_screen(
        update, context, "⏳ Generating standings export, please wait...", track=True
    )

    rows = _store(context).get_export_rows()
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=[
            "rank",
            "telegram_id",
            "username",
            "full_name",
            "email",
            "points",
            "tops",
            "zones",
            "challenges",
            "completed_routes",
            "completed_challenges",
        ],
    )
    writer.writeheader()
    writer.writerows(rows)
    payload = io.BytesIO(buf.getvalue().encode("utf-8"))
    payload.name = "climbx_standings.csv"
    _log_action(
        update,
        context,
        "export_csv",
        details=f"Exported standings CSV ({len(rows)} climbers)",
    )
    await update.effective_message.reply_document(
        document=payload,
        filename="climbx_standings.csv",
        caption=f"ClimbX League standings ({len(rows)} registered climbers).",
        reply_markup=_menu_button_markup(),
    )


async def _run_broadcast_text(
    message: Any, update: Update, context: ContextTypes.DEFAULT_TYPE, raw_text: str
) -> None:
    announcement = f"📢 ClimbX League Announcement\n\n{raw_text.strip()}"
    if len(announcement) > MAX_TELEGRAM_MESSAGE_LENGTH:
        await _render_screen(
            update,
            context,
            f"Announcement is too long ({len(announcement)}/{MAX_TELEGRAM_MESSAGE_LENGTH} chars).",
            reply_markup=_menu_button_markup(),
        )
        return

    students = _store(context).get_all_students()
    if not students:
        await _render_screen(
            update,
            context,
            "No registered students to broadcast to.",
            reply_markup=_menu_button_markup(),
        )
        return

    sent_count = 0
    throttle = len(students) > 20
    for student in students:
        chat_id = int(student["telegram_id"])
        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=announcement,
                reply_markup=_menu_button_markup(),
            )
            sent_count += 1
        except RetryAfter as exc:
            await asyncio.sleep(float(exc.retry_after) + 0.1)
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=announcement,
                    reply_markup=_menu_button_markup(),
                )
                sent_count += 1
            except Exception:
                LOGGER.warning("Failed to send broadcast to student %s after retry", chat_id)
        except Exception:
            LOGGER.warning("Failed to send broadcast to student %s", chat_id)
        if throttle:
            await asyncio.sleep(0.035)

    preview = raw_text.strip()
    if len(preview) > 80:
        preview = preview[:79] + "…"
    _log_action(
        update,
        context,
        "broadcast",
        details=f"Sent to {sent_count}/{len(students)} climbers: {preview}",
    )
    await _render_screen(
        update,
        context,
        f"Announcement sent to {sent_count}/{len(students)} registered students.",
        reply_markup=_menu_button_markup(),
        track=False,
    )


async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Broadcast an admin announcement via /broadcast <message>."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    parts = (update.effective_message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await _render_screen(
            update, context, "Usage: /broadcast <message>", reply_markup=_menu_button_markup()
        )
        return
    await _run_broadcast_text(update.effective_message, update, context, parts[1])


# ---------------------------------------------------------------------------
# Admin Routesetter Role Management (in-bot SQLite only)
# ---------------------------------------------------------------------------


def _format_routesetters_panel(
    context: ContextTypes.DEFAULT_TYPE,
) -> tuple[str, InlineKeyboardMarkup]:
    store = _store(context)
    db_rows = store.list_routesetters()

    lines = ["🔧 Routesetters Management", ""]
    kb: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton("➕ Add Routesetter", callback_data="gui:cmd:addroutesetter")]
    ]

    if not db_rows:
        lines.append("No routesetters configured yet (admins always have routesetter access).")
    else:
        for r in db_rows:
            tid = int(r["telegram_id"])
            if r["full_name"]:
                u_part = f" (@{r['username']})" if r["username"] else ""
                label = f"{r['full_name']}{u_part} — ID {tid}"
                btn_label = f"🗑️ Remove {r['full_name']} ({tid})"
            else:
                label = f"ID {tid} (unregistered)"
                btn_label = f"🗑️ Remove ID {tid}"
            lines.append(f"• {label}")
            kb.append(
                [InlineKeyboardButton(btn_label[:56], callback_data=f"rs:remove:{tid}")]
            )

    lines.append(
        "\nUse /addroutesetter <telegram_id> or /removeroutesetter <telegram_id>, or the buttons below."
    )
    kb.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def routesetters_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List and manage routesetters (/routesetters) for admins."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    text, markup = _format_routesetters_panel(context)
    await _render_screen(update, context, text, reply_markup=markup)


async def _grant_routesetter_role(
    message: Any, update: Update, context: ContextTypes.DEFAULT_TYPE, target_id: int
) -> None:
    store = _store(context)
    if target_id in _admin_ids():
        await _render_screen(
            update,
            context,
            f"User {target_id} is already an Admin (admins already have full routesetter permissions).",
            reply_markup=_menu_button_markup(),
        )
        return
    added = store.add_routesetter(
        target_id, added_by=update.effective_user.id if update.effective_user else None
    )
    if not added:
        await _render_screen(
            update,
            context,
            f"User {target_id} is already a Routesetter.",
            reply_markup=_menu_button_markup(),
        )
        return
    student = store.get_student(target_id)
    target_label = f"{student['full_name']} (ID {target_id})" if student else f"ID {target_id}"
    _log_action(
        update,
        context,
        "add_routesetter",
        target_type="user",
        target_id=target_id,
        details=f"Granted routesetter role to {target_label}",
    )
    await _render_screen(
        update,
        context,
        f"✅ Granted Routesetter role to {target_label}.",
        reply_markup=_with_menu_button(
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔧 Routesetters", callback_data="gui:cmd:routesetters")]]
            )
        ),
        track=False,
    )
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text=(
                "🔧 You have been granted the Routesetter role in ClimbX League!\n"
                "Open /menu or run /role to see your routesetter tools."
            ),
            reply_markup=_menu_button_markup(),
        )
    except Exception:
        LOGGER.debug("Could not notify user %s about new routesetter role", target_id)


async def _revoke_routesetter_role(
    message: Any,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    target_id: int,
    *,
    render: bool = True,
) -> tuple[bool, str]:
    store = _store(context)
    removed = store.remove_routesetter(target_id)
    if not removed:
        msg = f"User {target_id} is not a Routesetter."
        if render:
            await _render_screen(update, context, msg, reply_markup=_menu_button_markup())
        return False, msg

    student = store.get_student(target_id)
    target_label = f"{student['full_name']} (ID {target_id})" if student else f"ID {target_id}"
    _log_action(
        update,
        context,
        "remove_routesetter",
        target_type="user",
        target_id=target_id,
        details=f"Revoked routesetter role from {target_label}",
    )
    msg = f"🗑️ Removed Routesetter role from {target_label}."
    if render:
        await _render_screen(
            update, context, msg, reply_markup=_menu_button_markup(), track=False
        )
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text="ℹ️ Your Routesetter role in ClimbX League has been removed by an admin.",
            reply_markup=_menu_button_markup(),
        )
    except Exception:
        LOGGER.debug("Could not notify user %s about removed routesetter role", target_id)
    return True, msg


async def addroutesetter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Grant routesetter role via /addroutesetter <telegram_id>."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    target_id = (
        _parse_positive_int(context.args[0])
        if (context.args and len(context.args) == 1)
        else None
    )
    if target_id is None:
        await _render_screen(
            update,
            context,
            "Usage: /addroutesetter <telegram_id>",
            reply_markup=_menu_button_markup(),
        )
        return
    await _grant_routesetter_role(update.effective_message, update, context, target_id)


async def removeroutesetter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Revoke routesetter role via /removeroutesetter <telegram_id>."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    target_id = (
        _parse_positive_int(context.args[0])
        if (context.args and len(context.args) == 1)
        else None
    )
    if target_id is None:
        await _render_screen(
            update,
            context,
            "Usage: /removeroutesetter <telegram_id>",
            reply_markup=_menu_button_markup(),
        )
        return
    await _revoke_routesetter_role(update.effective_message, update, context, target_id)


async def _start_addroutesetter_flow(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    _clear_conversation_data(context)
    store = _store(context)
    admins = _admin_ids()
    existing_rs = {int(r["telegram_id"]) for r in store.list_routesetters()}
    candidates = [
        st
        for st in store.get_all_students()
        if int(st["telegram_id"]) not in admins and int(st["telegram_id"]) not in existing_rs
    ]
    kb: list[list[InlineKeyboardButton]] = []
    for st in candidates[:20]:
        tid = int(st["telegram_id"])
        u_part = f" (@{st['username']})" if st["username"] else ""
        kb.append(
            [
                InlineKeyboardButton(
                    f"➕ {st['full_name']}{u_part} ({tid})"[:56],
                    callback_data=f"rs:add:{tid}",
                )
            ]
        )
    kb.append(_nav_row(back_cb="rs:back", cancel_cb="rs:cancel"))
    prompt = (
        "🔧 Select a registered climber below to make them a Routesetter, "
        "or send any user's numeric Telegram ID (or /cancel):"
        if candidates
        else "🔧 Send the numeric Telegram ID of the user to grant the Routesetter role (or /cancel):"
    )
    await _render_screen(update, context, prompt, reply_markup=InlineKeyboardMarkup(kb))
    return ADDROUTESETTER_INPUT


async def addroutesetter_pick_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle picking a candidate climber, going back, or cancelling during ADDROUTESETTER_INPUT."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "rs:back":
        _clear_conversation_data(context)
        await query.answer()
        text, markup = _format_routesetters_panel(context)
        await _render_screen(update, context, text, reply_markup=markup)
        return ConversationHandler.END
    if data == "rs:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    parts = data.split(":")
    target_id = _parse_positive_int(parts[2]) if len(parts) == 3 and parts[1] == "add" else None
    if target_id is None:
        await query.answer("Invalid user ID.", show_alert=True)
        return ADDROUTESETTER_INPUT
    _clear_conversation_data(context)
    await query.answer()
    await _grant_routesetter_role(query.message, update, context, target_id)
    return ConversationHandler.END


async def addroutesetter_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed Telegram ID during ADDROUTESETTER_INPUT."""
    if not update.effective_message:
        return ConversationHandler.END
    if not _is_admin(update):
        _clear_conversation_data(context)
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    target_id = _parse_positive_int(update.effective_message.text or "")
    if target_id is None:
        await _render_screen(
            update,
            context,
            "Please enter a valid numeric Telegram ID (e.g. 123456789), or /cancel.",
            reply_markup=_nav_markup(back_cb="rs:back", cancel_cb="rs:cancel"),
        )
        return ADDROUTESETTER_INPUT
    _clear_conversation_data(context)
    await _grant_routesetter_role(update.effective_message, update, context, target_id)
    return ConversationHandler.END


async def routesetter_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline rs:remove:<id> clicks on the Routesetters panel."""
    query = update.callback_query
    if not query or not query.message:
        return
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return
    parts = (query.data or "").split(":")
    if len(parts) == 3 and parts[0] == "rs" and parts[1] == "remove":
        target_id = _parse_positive_int(parts[2])
        if target_id is None:
            await query.answer("Invalid user ID.", show_alert=True)
            return
        _ok, status_msg = await _revoke_routesetter_role(
            query.message, update, context, target_id, render=False
        )
        await query.answer(status_msg[:180])
        text, markup = _format_routesetters_panel(context)
        await _render_screen(update, context, f"{status_msg}\n\n{text}", reply_markup=markup)
        return
    await query.answer()


# ---------------------------------------------------------------------------
# Admin Audit Logs Viewer (/logs)
# ---------------------------------------------------------------------------


_ROLE_BADGES = {
    "admin": "🛡️",
    "routesetter": "🔧",
    "climber": "🧗",
    "unregistered": "👤",
}


def _format_logs_page(
    store: Any,
    role_filter: str = "all",
    page: int = 0,
    actor_id: Optional[int] = None,
) -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_audit_logs(role_filter=role_filter, actor_id=actor_id)
    total_pages = max(1, (total + LOGS_PAGE_SIZE - 1) // LOGS_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    rows = store.list_audit_logs(
        role_filter=role_filter,
        actor_id=actor_id,
        limit=LOGS_PAGE_SIZE,
        offset=page * LOGS_PAGE_SIZE,
    )

    filter_label = (
        f"User {actor_id}"
        if actor_id is not None
        else role_filter.capitalize()
    )
    header = f"📜 Audit Logs — {filter_label} (Page {page + 1}/{total_pages} · {total} entries)"
    lines = [header, ""]
    if not rows:
        lines.append("No log entries found for this filter.")
    else:
        for r in rows:
            badge = _ROLE_BADGES.get(str(r["actor_role"]), "•")
            ts = str(r["created_at"])[:16]
            detail_part = f" — {r['details']}" if r["details"] else ""
            lines.append(
                f"[{ts}] {badge} {r['actor_name']} (ID {r['actor_id']}) · {r['action']}{detail_part}"
            )

    def _fbtn(label: str, key: str) -> InlineKeyboardButton:
        marker = "✓ " if (actor_id is None and role_filter == key) else ""
        return InlineKeyboardButton(f"{marker}{label}", callback_data=f"logs:filter:{key}:0")

    kb: list[list[InlineKeyboardButton]] = [
        [
            _fbtn("All", "all"),
            _fbtn("🧗 Climbers", "climber"),
        ],
        [
            _fbtn("🔧 Routesetters", "routesetter"),
            _fbtn("🛡️ Admins", "admin"),
        ],
    ]
    if actor_id is None and total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    "⬅️ Prev", callback_data=f"logs:filter:{role_filter}:{page - 1}"
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                f"Page {page + 1}/{total_pages}",
                callback_data=f"logs:filter:{role_filter}:{page}",
            )
        )
        if page + 1 < total_pages:
            nav_row.append(
                InlineKeyboardButton(
                    "Next ➡️", callback_data=f"logs:filter:{role_filter}:{page + 1}"
                )
            )
        kb.append(nav_row)

    export_scope = role_filter if actor_id is None else "all"
    kb.append(
        [
            InlineKeyboardButton(
                "🔄 Refresh", callback_data=f"logs:filter:{export_scope}:{page}"
            ),
            InlineKeyboardButton(
                "📥 Export CSV", callback_data=f"logs:export:{export_scope}"
            ),
        ]
    )
    kb.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display filterable audit logs of past actions for admins (/logs [role|user_id])."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    role_filter = "all"
    actor_id: Optional[int] = None
    if context.args:
        arg = context.args[0].strip().lower()
        role_aliases = {
            "all": "all",
            "climber": "climber",
            "climbers": "climber",
            "routesetter": "routesetter",
            "routesetters": "routesetter",
            "setter": "routesetter",
            "admin": "admin",
            "admins": "admin",
            "unregistered": "unregistered",
        }
        if arg in role_aliases:
            role_filter = role_aliases[arg]
        else:
            parsed_uid = _parse_positive_int(arg)
            if parsed_uid is None:
                await _render_screen(
                    update,
                    context,
                    "Usage: /logs [all|climber|routesetter|admin|<telegram_id>]",
                    reply_markup=_menu_button_markup(),
                )
                return
            actor_id = parsed_uid

    text, markup = _format_logs_page(
        _store(context), role_filter=role_filter, page=0, actor_id=actor_id
    )
    await _render_screen(update, context, text, reply_markup=markup)


async def logs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle role filtering, pagination, refresh, and CSV export in /logs GUI."""
    query = update.callback_query
    if not query or not query.message:
        return
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return
    parts = (query.data or "").split(":")
    store = _store(context)

    if len(parts) == 4 and parts[0] == "logs" and parts[1] == "filter":
        role_filter = parts[2]
        if role_filter not in {"all", "climber", "routesetter", "admin"}:
            await query.answer("Invalid filter.", show_alert=True)
            return
        if not parts[3].isascii() or not parts[3].isdigit():
            await query.answer("Invalid page.", show_alert=True)
            return
        page = int(parts[3])
        await query.answer()
        text, markup = _format_logs_page(store, role_filter=role_filter, page=page)
        await _render_screen(update, context, text, reply_markup=markup)
        return

    if len(parts) == 3 and parts[0] == "logs" and parts[1] == "export":
        role_filter = parts[2]
        if role_filter not in {"all", "climber", "routesetter", "admin"}:
            await query.answer("Invalid export filter.", show_alert=True)
            return
        await query.answer("Generating logs CSV...")
        rows = store.get_all_audit_logs(role_filter=role_filter)
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=[
                "id",
                "created_at",
                "actor_id",
                "actor_name",
                "actor_role",
                "action",
                "target_type",
                "target_id",
                "details",
            ],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(r))
        payload = io.BytesIO(buf.getvalue().encode("utf-8"))
        payload.name = "climbx_audit_logs.csv"
        await query.message.reply_document(
            document=payload,
            filename="climbx_audit_logs.csv",
            caption=f"ClimbX League audit logs ({len(rows)} entries, filter: {role_filter}).",
            reply_markup=_menu_button_markup(),
        )
        return

    await query.answer("Invalid log action.", show_alert=True)


# ---------------------------------------------------------------------------
# Admin Point Adjustments (/adjustpoints) & Holiday Mode (/holidaymode)
# ---------------------------------------------------------------------------


def _parse_signed_int(raw: str) -> Optional[int]:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned[0] in {"+", "-"}:
        sign = -1 if cleaned[0] == "-" else 1
        digits = cleaned[1:].strip()
    else:
        sign = 1
        digits = cleaned
    if not digits or not digits.isascii() or not digits.isdigit():
        return None
    val = sign * int(digits)
    if val == 0:
        return None
    return val


async def _apply_point_adjustment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    target_id: int,
    delta: int,
    reason: Optional[str],
) -> None:
    store = _store(context)
    admin_id = update.effective_user.id if update.effective_user else None
    student = store.get_student(target_id)
    if student is None:
        await _render_screen(
            update,
            context,
            f"Climber {target_id} is not registered.",
            reply_markup=_menu_button_markup(),
        )
        return
    adj_id = store.add_point_adjustment(
        target_id, delta, reason=reason, admin_id=admin_id
    )
    prof = store.get_student_profile(target_id)
    new_total = int(prof["points"]) if prof else delta
    sign_str = f"+{delta}" if delta > 0 else str(delta)
    reason_suffix = f" (Reason: {reason})" if reason else ""
    _log_action(
        update,
        context,
        "adjust_points",
        target_type="user",
        target_id=target_id,
        details=f"Adjustment #{adj_id}: {sign_str} pts to {student['full_name']} (ID {target_id}){reason_suffix}",
    )
    await _render_screen(
        update,
        context,
        f"✅ Point adjustment applied (#{adj_id}):\n"
        f"• Climber: {student['full_name']} (ID {target_id})\n"
        f"• Change: {sign_str} points{reason_suffix}\n"
        f"• New Total Score: {new_total} pts",
        reply_markup=_menu_button_markup(),
        track=False,
    )
    notif_reason = f"\nReason: {reason}" if reason else ""
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text=(
                f"⚖️ An admin adjusted your league points by {sign_str} pts.{notif_reason}\n"
                f"Your new total score is {new_total} pts."
            ),
            reply_markup=_menu_button_markup(),
        )
    except Exception:
        LOGGER.debug("Could not notify student %s about point adjustment", target_id)


async def _prompt_adjustpoints_user(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    store = _store(context)
    students = store.get_all_students()
    if not students:
        _clear_conversation_data(context)
        await _render_screen(
            update,
            context,
            "No registered climbers found.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    kb: list[list[InlineKeyboardButton]] = []
    for st in students[:20]:
        tid = int(st["telegram_id"])
        u_part = f" (@{st['username']})" if st["username"] else ""
        kb.append(
            [
                InlineKeyboardButton(
                    f"👤 {st['full_name']}{u_part} ({tid})"[:56],
                    callback_data=f"adjpts:pick:{tid}",
                )
            ]
        )
    kb.append(_nav_row(cancel_cb="adjpts:cancel"))
    await _render_screen(
        update,
        context,
        "➕/➖ Select a climber below to add or subtract points (or send their Telegram ID / @username, or /cancel):",
        reply_markup=InlineKeyboardMarkup(kb),
    )
    return ADJUSTPOINTS_USER


async def _prompt_adjustpoints_delta(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    target_id = context.user_data.get("adjustpoints_target_id")
    st = _store(context).get_student(int(target_id)) if target_id else None
    name_label = f"{st['full_name']} (ID {target_id})" if st else f"ID {target_id}"
    await _render_screen(
        update,
        context,
        f"⚖️ Climber: {name_label}\n"
        "Send the number of points to add or subtract (e.g. +15, 20, or -10), or /cancel:",
        reply_markup=_nav_markup(back_cb="adjpts:back", cancel_cb="adjpts:cancel"),
    )
    return ADJUSTPOINTS_DELTA


async def _prompt_adjustpoints_reason(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    delta = int(context.user_data.get("adjustpoints_delta", 0))
    sign_str = f"+{delta}" if delta > 0 else str(delta)
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Skip Reason ➡️", callback_data="adjpts:skip_reason")],
            _nav_row(back_cb="adjpts:back", cancel_cb="adjpts:cancel"),
        ]
    )
    await _render_screen(
        update,
        context,
        f"⚖️ Point change: {sign_str} pts\n"
        "Send an optional reason for this point adjustment (or tap Skip Reason ➡️ / send /skip), or /cancel:",
        reply_markup=kb,
    )
    return ADJUSTPOINTS_REASON


async def adjustpoints_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /adjustpoints [target] [delta] [reason] or start interactive point adjustment wizard."""
    if not update.effective_user:
        return ConversationHandler.END
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    _clear_conversation_data(context)
    args = list(context.args or [])
    if not args:
        return await _prompt_adjustpoints_user(update, context)
    if len(args) < 2:
        await _render_screen(
            update,
            context,
            "Usage: /adjustpoints <telegram_id|@username> <+delta|-delta> [reason]",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    store = _store(context)
    found = store.find_student(args[0])
    if found is None:
        await _render_screen(
            update,
            context,
            f"No registered climber found matching '{args[0]}'.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    delta = _parse_signed_int(args[1])
    if delta is None:
        await _render_screen(
            update,
            context,
            "Please provide a valid non-zero integer delta (e.g. +15 or -10).\n"
            "Usage: /adjustpoints <telegram_id|@username> <+delta|-delta> [reason]",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    reason = _sanitize_single_line(" ".join(args[2:])) if len(args) > 2 else None
    await _apply_point_adjustment(
        update, context, int(found["telegram_id"]), delta, reason
    )
    return ConversationHandler.END


async def adjustpoints_user_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle picking a user or cancelling in ADJUSTPOINTS_USER."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "adjpts:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    parts = data.split(":")
    target_id = _parse_positive_int(parts[2]) if len(parts) == 3 and parts[1] == "pick" else None
    if target_id is None or not _store(context).is_registered(target_id):
        await query.answer("Invalid climber selection.", show_alert=True)
        return ADJUSTPOINTS_USER
    context.user_data["adjustpoints_target_id"] = target_id
    await query.answer()
    return await _prompt_adjustpoints_delta(update, context)


async def adjustpoints_user_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed Telegram ID or @username in ADJUSTPOINTS_USER."""
    if not update.effective_message:
        return ConversationHandler.END
    found = _store(context).find_student(update.effective_message.text or "")
    if found is None:
        await _render_screen(
            update,
            context,
            "No registered climber found. Please select a climber button or enter a valid Telegram ID / @username, or /cancel:",
            reply_markup=_nav_markup(cancel_cb="adjpts:cancel"),
        )
        return ADJUSTPOINTS_USER
    context.user_data["adjustpoints_target_id"] = int(found["telegram_id"])
    return await _prompt_adjustpoints_delta(update, context)


async def adjustpoints_delta_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Back or Cancel in ADJUSTPOINTS_DELTA."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "adjpts:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    if data == "adjpts:back":
        await query.answer()
        return await _prompt_adjustpoints_user(update, context)
    await query.answer("Invalid action.", show_alert=True)
    return ADJUSTPOINTS_DELTA


async def adjustpoints_delta_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle signed integer delta input in ADJUSTPOINTS_DELTA."""
    if not update.effective_message:
        return ConversationHandler.END
    delta = _parse_signed_int(update.effective_message.text or "")
    if delta is None:
        await _render_screen(
            update,
            context,
            "Please enter a non-zero integer to add or subtract (e.g. +15, 20, or -10), or /cancel:",
            reply_markup=_nav_markup(back_cb="adjpts:back", cancel_cb="adjpts:cancel"),
        )
        return ADJUSTPOINTS_DELTA
    context.user_data["adjustpoints_delta"] = delta
    return await _prompt_adjustpoints_reason(update, context)


async def adjustpoints_reason_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Skip Reason, Back, or Cancel in ADJUSTPOINTS_REASON."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "adjpts:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    if data == "adjpts:back":
        await query.answer()
        return await _prompt_adjustpoints_delta(update, context)
    if data == "adjpts:skip_reason":
        target_id = context.user_data.get("adjustpoints_target_id")
        delta = context.user_data.get("adjustpoints_delta")
        _clear_conversation_data(context)
        await query.answer("Applying adjustment...")
        if isinstance(target_id, int) and isinstance(delta, int):
            await _apply_point_adjustment(update, context, target_id, delta, None)
        return ConversationHandler.END
    await query.answer("Invalid action.", show_alert=True)
    return ADJUSTPOINTS_REASON


async def adjustpoints_reason_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed reason or /skip in ADJUSTPOINTS_REASON."""
    if not update.effective_message:
        return ConversationHandler.END
    raw = _sanitize_single_line(update.effective_message.text or "")
    reason = None if raw.lower() in {"/skip", "skip", "none"} or not raw else raw
    target_id = context.user_data.get("adjustpoints_target_id")
    delta = context.user_data.get("adjustpoints_delta")
    _clear_conversation_data(context)
    if isinstance(target_id, int) and isinstance(delta, int):
        await _apply_point_adjustment(update, context, target_id, delta, reason)
    return ConversationHandler.END


def _format_holiday_mode_panel(
    store: Any,
) -> tuple[str, InlineKeyboardMarkup]:
    active = store.is_holiday_mode()
    pts = store.get_holiday_climb_points()
    pend_cnt = len(store.pending_holiday_submissions())
    all_hol = store.all_holiday_submissions("approved")
    status_line = (
        "🟢 ACTIVE (Normal route/challenge submissions & 4-day period bonuses paused)"
        if active
        else "⚪ INACTIVE (Normal league running)"
    )
    text = (
        "🏖️ Holiday Mode Management\n\n"
        f"• Status: {status_line}\n"
        f"• Holiday Climb Points: {pts} pts (awarded at most once per climber)\n"
        f"• Approved Holiday Climbs: {len(all_hol)}\n"
        f"• Pending Holiday Reviews: {pend_cnt}\n\n"
        "When Holiday Mode is active, normal route/challenge submissions and 4-day period progression are paused, "
        "and climbers can submit a video or photo via /submitholiday to earn holiday climbing points."
    )
    toggle_btn = (
        InlineKeyboardButton(
            "▶️ Deactivate Holiday Mode (Resume League)",
            callback_data="holiday:toggle:off",
        )
        if active
        else InlineKeyboardButton(
            "🏖️ Activate Holiday Mode",
            callback_data="holiday:toggle:on",
        )
    )
    kb = InlineKeyboardMarkup(
        [
            [toggle_btn],
            [InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")],
        ]
    )
    return text, kb


async def holidaymode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Manage Holiday Mode via /holidaymode [on|off|toggle|points <pts>] for admins."""
    if not update.effective_message:
        return
    if not _is_admin(update):
        await _render_screen(
            update, context, "Admin access required.", reply_markup=_menu_button_markup()
        )
        return
    store = _store(context)
    args = list(context.args or [])
    if not args:
        text, kb = _format_holiday_mode_panel(store)
        await _render_screen(update, context, text, reply_markup=kb)
        return

    subcmd = args[0].strip().lower()
    if subcmd in {"on", "activate", "enable", "true", "1"} and len(args) == 1:
        store.set_holiday_mode(True)
        _log_action(
            update,
            context,
            "set_holiday_mode",
            details="Activated Holiday Mode",
        )
        text, kb = _format_holiday_mode_panel(store)
        await _render_screen(
            update,
            context,
            f"🏖️ Holiday Mode activated!\n\n{text}",
            reply_markup=kb,
        )
        return
    if subcmd in {"off", "deactivate", "disable", "false", "0"} and len(args) == 1:
        store.set_holiday_mode(False)
        _log_action(
            update,
            context,
            "set_holiday_mode",
            details="Deactivated Holiday Mode",
        )
        text, kb = _format_holiday_mode_panel(store)
        await _render_screen(
            update,
            context,
            f"▶️ Holiday Mode deactivated — normal league resumed!\n\n{text}",
            reply_markup=kb,
        )
        return
    if subcmd == "toggle" and len(args) == 1:
        new_state = not store.is_holiday_mode()
        store.set_holiday_mode(new_state)
        _log_action(
            update,
            context,
            "set_holiday_mode",
            details=f"{'Activated' if new_state else 'Deactivated'} Holiday Mode",
        )
        text, kb = _format_holiday_mode_panel(store)
        await _render_screen(update, context, text, reply_markup=kb)
        return
    if subcmd == "points" and len(args) == 2:
        pts = _parse_positive_int(args[1])
        if pts is None:
            await _render_screen(
                update,
                context,
                "Usage: /holidaymode [on|off|toggle|points <positive_int>]",
                reply_markup=_menu_button_markup(),
            )
            return
        store.set_holiday_climb_points(pts)
        _log_action(
            update,
            context,
            "set_holiday_points",
            details=f"Set holiday climb points to {pts} pts",
        )
        text, kb = _format_holiday_mode_panel(store)
        await _render_screen(
            update,
            context,
            f"✅ Holiday climb points updated to {pts} pts.\n\n{text}",
            reply_markup=kb,
        )
        return

    await _render_screen(
        update,
        context,
        "Usage: /holidaymode [on|off|toggle|points <positive_int>]",
        reply_markup=_menu_button_markup(),
    )


async def holiday_mode_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle holiday:toggle:(on|off) inline button clicks."""
    query = update.callback_query
    if not query:
        return
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "holiday" or parts[1] != "toggle" or parts[2] not in {"on", "off"}:
        await query.answer("Invalid holiday mode action.", show_alert=True)
        return
    store = _store(context)
    activate = parts[2] == "on"
    store.set_holiday_mode(activate)
    _log_action(
        update,
        context,
        "set_holiday_mode",
        details=f"{'Activated' if activate else 'Deactivated'} Holiday Mode",
    )
    await query.answer(
        "Holiday Mode activated!" if activate else "Holiday Mode deactivated!"
    )
    text, kb = _format_holiday_mode_panel(store)
    await _render_screen(update, context, text, reply_markup=kb)


# ---------------------------------------------------------------------------
# GUI Entry & Callback Routers
# ---------------------------------------------------------------------------


async def gui_conversation_entry_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Enter multi-step conversations directly from GUI inline dashboard buttons."""
    query = update.callback_query
    if not query or not query.message or not update.effective_user:
        return ConversationHandler.END
    data = query.data or ""

    if data == "gui:cmd:register":
        await query.answer()
        return await register_start(update, context)

    if data == "gui:cmd:editprofile":
        await query.answer()
        return await editprofile_start(update, context)

    if data == "gui:cmd:submit":
        await query.answer()
        _clear_conversation_data(context)
        return await prompt_open_routes_for_submit(
            update, context, update.effective_user.id
        )

    if data == "gui:cmd:submitchallenge":
        await query.answer()
        _clear_conversation_data(context)
        return await prompt_open_challenges_for_submit(
            update, context, update.effective_user.id
        )

    if data == "gui:cmd:submitholiday":
        await query.answer()
        return await submit_holiday_start(update, context)

    if data == "gui:cmd:createduo":
        await query.answer()
        context.args = []
        return await create_duo_entry(update, context)

    if data == "gui:cmd:leaveduo":
        await query.answer()
        return await leave_duo_entry(update, context)

    if data == "gui:cmd:addroute":
        if not _can_manage_routes(update, context):
            await query.answer("Routesetter or admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        return await _start_interactive_addroute(update, context, None)

    if data == "gui:cmd:editroute":
        if not _can_manage_routes(update, context):
            await query.answer("Routesetter or admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        return await start_editroute_picker(update, context)

    if data == "gui:cmd:addchallenge":
        if not _can_manage_routes(update, context):
            await query.answer("Routesetter or admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        return await _start_interactive_addchallenge(update, context, None)

    if data == "gui:cmd:editchallenge":
        if not _can_manage_routes(update, context):
            await query.answer("Routesetter or admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        return await start_editchallenge_picker(update, context)

    if data == "gui:cmd:addroutesetter":
        if not _is_admin(update):
            await query.answer("Admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        return await _start_addroutesetter_flow(update, context)

    if data == "gui:cmd:adjustpoints":
        if not _is_admin(update):
            await query.answer("Admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        _clear_conversation_data(context)
        return await _prompt_adjustpoints_user(update, context)

    if data == "gui:cmd:broadcast":
        if not _is_admin(update):
            await query.answer("Admin access required.", show_alert=True)
            return ConversationHandler.END
        await query.answer()
        _clear_conversation_data(context)
        context.user_data["gui_action"] = "broadcast"
        await _render_screen(
            update,
            context,
            "📢 Type the announcement message to broadcast to all registered climbers (or /cancel):",
            reply_markup=_nav_markup(cancel_cb="gui:cancel_prompt"),
        )
        return GUI_PROMPT_INPUT

    return ConversationHandler.END


async def gui_cancel_prompt_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Cancel a GUI single-turn prompt (such as broadcast) via inline button."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    _clear_conversation_data(context)
    await query.answer("Cancelled.")
    await _render_screen(
        update, context, "Cancelled.", reply_markup=_menu_button_markup()
    )
    return ConversationHandler.END


async def gui_prompt_input_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Process single-turn text prompts started from GUI buttons (broadcast)."""
    if not update.effective_message:
        return ConversationHandler.END
    action = context.user_data.get("gui_action")
    text = (update.effective_message.text or "").strip()

    if action == "broadcast":
        if not _is_admin(update):
            _clear_conversation_data(context)
            await _render_screen(
                update, context, "Admin access required.", reply_markup=_menu_button_markup()
            )
            return ConversationHandler.END
        if not text:
            await _render_screen(
                update,
                context,
                "Please enter a non-empty broadcast message, or /cancel.",
                reply_markup=_nav_markup(cancel_cb="gui:cancel_prompt"),
            )
            return GUI_PROMPT_INPUT
        _clear_conversation_data(context)
        await _run_broadcast_text(update.effective_message, update, context, text)
        return ConversationHandler.END

    _clear_conversation_data(context)
    return ConversationHandler.END


async def gui_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle '📋 Open Menu' button clicks, paged menu tabs, and GUI command/picker callbacks."""
    query = update.callback_query
    if not query or not query.message or not update.effective_user:
        return
    data = query.data or ""
    store = _store(context)
    user_id = update.effective_user.id
    is_admin = _is_admin(update)

    if data == "gui:menu":
        await query.answer()
        await _send_role_menus(query.message, update, context)
        return

    parts = data.split(":")
    if len(parts) == 3 and parts[0] == "gui" and parts[1] == "menu":
        if not parts[2].isascii() or not parts[2].isdigit():
            await query.answer("Invalid menu page.", show_alert=True)
            return
        requested_page = int(parts[2])
        await query.answer()
        await _send_role_menus(query.message, update, context, page=requested_page)
        return

    if len(parts) == 3 and parts[0] == "gui" and parts[1] == "commands":
        if not parts[2].isascii() or not parts[2].isdigit():
            await query.answer("Invalid commands page.", show_alert=True)
            return
        requested_page = int(parts[2])
        await query.answer()
        await _send_commands_page(update, context, page=requested_page)
        return

    if len(parts) < 3 or parts[0] != "gui":
        await query.answer()
        return

    sub_action = parts[1]
    if sub_action == "withdraw":
        route_id = _parse_positive_int(parts[2])
        if route_id is None:
            await query.answer("Invalid route.", show_alert=True)
            return
        ok, msg = await perform_withdraw(context.bot, store, user_id, route_id)
        if not ok:
            await query.answer("No pending submission for that route.", show_alert=True)
            return
        _log_action(
            update,
            context,
            "withdraw_route",
            target_type="route",
            target_id=route_id,
            details=msg,
        )
        await query.answer("Submission withdrawn.")
        await _render_screen(
            update, context, msg, reply_markup=_menu_button_markup(), track=False
        )
        return

    if sub_action == "withdraw_challenge":
        chal_id = _parse_positive_int(parts[2])
        if chal_id is None:
            await query.answer("Invalid challenge.", show_alert=True)
            return
        ok, msg = await perform_withdraw_challenge(context.bot, store, user_id, chal_id)
        if not ok:
            await query.answer("No pending submission for that challenge.", show_alert=True)
            return
        _log_action(
            update,
            context,
            "withdraw_challenge",
            target_type="challenge",
            target_id=chal_id,
            details=msg,
        )
        await query.answer("Challenge submission withdrawn.")
        await _render_screen(
            update, context, msg, reply_markup=_menu_button_markup(), track=False
        )
        return

    if sub_action == "withdraw_holiday":
        ok, msg = await perform_withdraw_holiday(context.bot, store, user_id)
        if not ok:
            await query.answer("No pending holiday submission.", show_alert=True)
            return
        _log_action(
            update,
            context,
            "withdraw_holiday",
            target_type="holiday_submission",
            details=msg,
        )
        await query.answer("Holiday submission withdrawn.")
        await _render_screen(
            update, context, msg, reply_markup=_menu_button_markup(), track=False
        )
        return

    if sub_action == "viewsub":
        if not is_admin:
            await query.answer("Admin access required.", show_alert=True)
            return
        sub_id = _parse_positive_int(parts[2])
        sub = store.get_submission(sub_id) if sub_id else None
        if sub is None:
            await query.answer("Submission not found.", show_alert=True)
            return
        await query.answer()
        context.args = [str(sub_id)]
        await view_submission(update, context)
        return

    if sub_action == "viewcsub":
        if not is_admin:
            await query.answer("Admin access required.", show_alert=True)
            return
        sub_id = _parse_positive_int(parts[2])
        sub = store.get_challenge_submission(sub_id) if sub_id else None
        if sub is None:
            await query.answer("Challenge submission not found.", show_alert=True)
            return
        await query.answer()
        context.args = [str(sub_id)]
        await view_challenge_submission_cmd(update, context)
        return

    if sub_action == "viewhsub":
        if not is_admin:
            await query.answer("Admin access required.", show_alert=True)
            return
        sub_id = _parse_positive_int(parts[2])
        sub = store.get_holiday_submission(sub_id) if sub_id else None
        if sub is None or not update.effective_chat:
            await query.answer("Holiday submission not found.", show_alert=True)
            return
        await query.answer()
        await send_pending_holiday_review_card(
            context.bot, store, update.effective_chat.id, query.message, sub
        )
        return

    if sub_action == "cmd":
        cmd = parts[2]
        context.args = []
        student_cmds = {
            "routes": routes,
            "route": route_info,
            "challenges": challenges_cmd,
            "challenge": challenge_info_cmd,
            "duos": duos_cmd,
            "duo": duo_info_cmd,
            "profile": profile,
            "profiles": profiles_cmd,
            "leaderboard": leaderboard,
            "role": role_status,
            "admin": role_status,
            "rules": rules_command,
            "points": rules_command,
            "commands": commands_command,
            "help": rules_command,
        }
        if cmd in student_cmds:
            await query.answer()
            await student_cmds[cmd](update, context)
            return

        if cmd == "withdraw":
            await query.answer()
            info = store.get_student_profile(user_id)
            if not info:
                await _render_screen(
                    update,
                    context,
                    "Please register first with /register.",
                    reply_markup=_menu_button_markup(),
                )
                return
            pend_routes = info["pending_routes"]
            pend_chals = info.get("pending_challenges", [])
            pend_hol = info.get("pending_holiday")
            if not pend_routes and not pend_chals and not pend_hol:
                await _render_screen(
                    update,
                    context,
                    "You have no pending submissions to withdraw.",
                    reply_markup=_menu_button_markup(),
                )
                return
            kb = [
                [
                    InlineKeyboardButton(
                        f"🧗 Withdraw Route #{r['route_id']} {r['name']}",
                        callback_data=f"gui:withdraw:{r['route_id']}",
                    )
                ]
                for r in pend_routes
            ]
            kb.extend(
                [
                    [
                        InlineKeyboardButton(
                            f"🎯 Withdraw Challenge #{c['challenge_id']} {c['name']}",
                            callback_data=f"gui:withdraw_challenge:{c['challenge_id']}",
                        )
                    ]
                    for c in pend_chals
                ]
            )
            if pend_hol is not None:
                kb.append(
                    [
                        InlineKeyboardButton(
                            f"🏖️ Withdraw Holiday Climb #{pend_hol['submission_id']}",
                            callback_data=f"gui:withdraw_holiday:{pend_hol['submission_id']}",
                        )
                    ]
                )
            kb.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
            await _render_screen(
                update,
                context,
                "Select a pending submission to withdraw:",
                reply_markup=InlineKeyboardMarkup(kb),
            )
            return

        if cmd == "routes_all":
            if not _can_manage_routes(update, context):
                await query.answer("Routesetter or admin access required.", show_alert=True)
                return
            await query.answer()
            context.args = ["all"]
            await routes(update, context)
            return

        if cmd == "route_all":
            if not _can_manage_routes(update, context):
                await query.answer("Routesetter or admin access required.", show_alert=True)
                return
            await query.answer()
            context.args = ["all"]
            await route_info(update, context)
            return

        if cmd == "challenges_all":
            if not _can_manage_routes(update, context):
                await query.answer("Routesetter or admin access required.", show_alert=True)
                return
            await query.answer()
            context.args = ["all"]
            await challenges_cmd(update, context)
            return

        if cmd == "challenge_all":
            if not _can_manage_routes(update, context):
                await query.answer("Routesetter or admin access required.", show_alert=True)
                return
            await query.answer()
            context.args = ["all"]
            await challenge_info_cmd(update, context)
            return

        if not is_admin:
            await query.answer("Admin access required.", show_alert=True)
            return

        if cmd == "submission":
            await query.answer()
            subs = store.all_submissions(status_filter="all")
            csubs = store.all_challenge_submissions(status_filter="all")
            hsubs = store.all_holiday_submissions(status_filter="all")
            if not subs and not csubs and not hsubs:
                await _render_screen(
                    update,
                    context,
                    "No submissions found.",
                    reply_markup=_menu_button_markup(),
                )
                return
            kb = [
                [
                    InlineKeyboardButton(
                        f"🧗 #{s['id']} {s['full_name']} - {s['route_name']} ({s['status']})"[:56],
                        callback_data=f"gui:viewsub:{s['id']}",
                    )
                ]
                for s in subs[:15]
            ]
            kb.extend(
                [
                    [
                        InlineKeyboardButton(
                            f"🎯 #{c['id']} {c['full_name']} - {c['challenge_name']} ({c['status']})"[:56],
                            callback_data=f"gui:viewcsub:{c['id']}",
                        )
                    ]
                    for c in csubs[:10]
                ]
            )
            kb.extend(
                [
                    [
                        InlineKeyboardButton(
                            f"🏖️ #{h['id']} {h['full_name']} - Holiday Climb ({h['status']})"[:56],
                            callback_data=f"gui:viewhsub:{h['id']}",
                        )
                    ]
                    for h in hsubs[:10]
                ]
            )
            kb.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
            await _render_screen(
                update,
                context,
                "🔎 Select a route, challenge, or holiday submission to view its proof & review card:",
                reply_markup=InlineKeyboardMarkup(kb),
            )
            return

        admin_cmds = {
            "pending": pending,
            "submissions": all_submissions_cmd,
            "challengesubmissions": all_challenge_submissions_cmd,
            "profilerequests": regrequests_cmd,
            "regrequests": regrequests_cmd,
            "routesetters": routesetters_cmd,
            "holidaymode": holidaymode_cmd,
            "logs": logs_cmd,
            "export": export_results,
        }
        if cmd in admin_cmds:
            await query.answer()
            await admin_cmds[cmd](update, context)
            return

    await query.answer()
