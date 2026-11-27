"""Duos browsing, creation, join requests, creator approval, and leave/auto-delete handlers."""

from __future__ import annotations

import logging
from typing import Any, Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from common import (
    CREATEDUO_NAME,
    LEAVEDUO_CONFIRM,
    _clear_conversation_data,
    _log_action,
    _menu_button_markup,
    _nav_markup,
    _parse_positive_int,
    _render_screen,
    _sanitize_single_line,
    _store,
    _with_menu_button,
)
from store import Duo, LeagueStore

LOGGER = logging.getLogger(__name__)


def _duos_list_markup(
    store: LeagueStore, user_id: Optional[int]
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton("🔎 Duo Info", callback_data="gui:cmd:duo")]
    ]
    if user_id is not None and store.is_registered(user_id):
        my_duo = store.get_student_duo(user_id)
        if my_duo is None:
            rows.append(
                [InlineKeyboardButton("➕ Create Duo", callback_data="gui:cmd:createduo")]
            )
        else:
            rows.append(
                [
                    InlineKeyboardButton(
                        f"⭐ My Duo (#{my_duo.id})",
                        callback_data=f"duo:view:{my_duo.id}",
                    ),
                    InlineKeyboardButton("🚪 Leave Duo", callback_data="gui:cmd:leaveduo"),
                ]
            )
    return _with_menu_button(InlineKeyboardMarkup(rows))


async def duos_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List all duos with open/full status badges and personal duo info (/duos)."""
    if not update.effective_message:
        return
    store = _store(context)
    user_id = update.effective_user.id if update.effective_user else None
    all_duos = store.list_duos()
    markup = _duos_list_markup(store, user_id)

    if not all_duos:
        msg = "No duos have been created yet."
        if user_id is not None and store.is_registered(user_id):
            msg += "\nUse /createduo <name> or tap ➕ Create Duo below to start a duo!"
        await _render_screen(update, context, msg, reply_markup=markup)
        return

    my_duo = store.get_student_duo(user_id) if user_id is not None else None
    weekly_rate = store.get_duo_weekly_bonus_points()
    lines: list[str] = ["👥 ClimbX League Duos:"]
    for duo in all_duos:
        is_mine = my_duo is not None and my_duo.id == duo.id
        badge = "⭐ " if is_mine else ""
        status_label = "🔴 Full (2/2)" if duo.is_full else "🟢 Open (1/2)"
        members_str = ", ".join(duo.member_names) if duo.member_names else "No members"
        mine_suffix = " (Your Duo)" if is_mine else ""
        lines.append(
            f"{badge}#{duo.id}: {duo.name} — {members_str} [{status_label}]{mine_suffix}"
        )

    lines.append(
        f"\n🏆 Weekly Duo Bonus: +{weekly_rate} pts to both members whenever both register at least one approved climb during the same week."
    )
    if user_id is not None and store.is_registered(user_id):
        if my_duo is not None:
            lines.append(f"⭐ Your Duo: #{my_duo.id} {my_duo.name}")
        else:
            lines.append(
                "💡 You are not in a duo yet. Tap ➕ Create Duo or inspect an open duo with /duo <id> to send a join request!"
            )
    lines.append("Tip: Use /duo <id> for full duo details & join requests.")
    await _render_screen(update, context, "\n".join(lines), reply_markup=markup)


def _format_duo_details_text(
    details: dict[str, Any], store: LeagueStore, user_id: Optional[int]
) -> str:
    duo: Duo = details["duo"]
    members: list[dict[str, Any]] = details["members"]
    is_full: bool = details["is_full"]
    weekly_rate: int = details["weekly_bonus_rate"]
    weekly_count: int = details["weekly_bonus_count"]
    weekly_pts: int = details["weekly_bonus_points_each"]
    both_this_week: bool = details["current_week_both_climbed"]

    status_str = (
        "🔴 Full (2/2 — not accepting join requests)"
        if is_full
        else "🟢 Open (1/2 — accepting join requests)"
    )
    lines = [
        f"👥 Duo #{duo.id}: {duo.name}",
        f"📌 Status: {status_str}",
        f"👤 Participants ({len(members)}/2):",
    ]
    for m in members:
        role_tag = " [Creator]" if m["is_creator"] else ""
        u_tag = f" (@{m['username']})" if m["username"] else ""
        week_tag = (
            "✅ Climbed this week"
            if m["climbed_this_week"]
            else "⏳ No climb yet this week"
        )
        lines.append(f"• {m['full_name']}{u_tag}{role_tag} — {week_tag}")

    week_word = "week" if weekly_count == 1 else "weeks"
    lines.extend(
        [
            f"🏆 Weekly Bonus Rule: +{weekly_rate} pts each when both climb in the same week",
            f"🏅 Completed Duo Weeks: {weekly_count} {week_word} (+{weekly_pts} pts earned each)",
            f"📅 This Week's Duo Bonus: {'✅ Achieved!' if both_this_week else '⏳ In progress'}",
        ]
    )

    if details["viewer_is_member"]:
        lines.append("\n⭐ Your status: Member of this duo")
        if details["viewer_is_creator"] and details["pending_requests"]:
            lines.append("\n📩 Pending Join Requests:")
            for req in details["pending_requests"]:
                lines.append(
                    f"• Request #{req['id']} from {req['requester_full_name']} (@{req['requester_display_name']})"
                )
    elif is_full:
        lines.append("\n🔴 This duo is full (2/2). Join requests are not allowed.")
    elif user_id is not None and store.is_registered(user_id):
        viewer_duo = store.get_student_duo(user_id)
        if viewer_duo is not None:
            lines.append(
                f"\nℹ️ You are already in Duo #{viewer_duo.id} '{viewer_duo.name}'. Leave your current duo first if you wish to join another."
            )
        elif details["viewer_has_pending_request"]:
            lines.append(
                "\n⏳ Your status: Join request sent (awaiting approval from the duo creator)."
            )
        else:
            lines.append(
                "\n📝 Your status: Not a member — tap 📩 Request to Join Duo below to ask the creator to join!"
            )
    else:
        lines.append("\n📝 Register with /register to create or join a duo.")

    return "\n".join(lines)


def _duo_details_keyboard(
    details: dict[str, Any], store: LeagueStore, user_id: Optional[int]
) -> InlineKeyboardMarkup:
    duo: Duo = details["duo"]
    rows: list[list[InlineKeyboardButton]] = []
    if details["viewer_is_member"]:
        if details["viewer_is_creator"] and details["pending_requests"]:
            for req in details["pending_requests"]:
                rid = int(req["id"])
                rname = str(req["requester_display_name"])[:20]
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"✅ Accept {rname}",
                            callback_data=f"duoreq:approve:{rid}",
                        ),
                        InlineKeyboardButton(
                            f"❌ Reject {rname}",
                            callback_data=f"duoreq:reject:{rid}",
                        ),
                    ]
                )
        rows.append(
            [InlineKeyboardButton("🚪 Leave Duo", callback_data="gui:cmd:leaveduo")]
        )
    elif (
        not details["is_full"]
        and user_id is not None
        and store.is_registered(user_id)
        and store.get_student_duo(user_id) is None
        and not details["viewer_has_pending_request"]
    ):
        rows.append(
            [
                InlineKeyboardButton(
                    "📩 Request to Join Duo", callback_data=f"duo:join:{duo.id}"
                )
            ]
        )

    rows.append([InlineKeyboardButton("👥 All Duos", callback_data="gui:cmd:duos")])
    return _with_menu_button(InlineKeyboardMarkup(rows))


async def _send_duo_details(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    store: LeagueStore,
    duo_id: int,
    user_id: Optional[int],
) -> None:
    details = store.get_duo_details(duo_id, viewer_id=user_id)
    if details is None:
        await _render_screen(
            update,
            context,
            f"Duo #{duo_id} not found.",
            reply_markup=_menu_button_markup(),
        )
        return
    text = _format_duo_details_text(details, store, user_id)
    markup = _duo_details_keyboard(details, store, user_id)
    await _render_screen(update, context, text, reply_markup=markup)


async def duo_info_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display an inline duo picker or full details for /duo [duo_id]."""
    if not update.effective_message:
        return
    store = _store(context)
    args = list(context.args or [])
    user_id = update.effective_user.id if update.effective_user else None

    if not args:
        all_duos = store.list_duos()
        if not all_duos:
            await _render_screen(
                update,
                context,
                "No duos have been created yet.",
                reply_markup=_duos_list_markup(store, user_id),
            )
            return
        keyboard: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    f"#{d.id} {d.name} ({d.member_count}/2 · {'Full 🔴' if d.is_full else 'Open 🟢'})",
                    callback_data=f"duo:view:{d.id}",
                )
            ]
            for d in all_duos[:25]
        ]
        keyboard.append(
            [InlineKeyboardButton("👥 All Duos", callback_data="gui:cmd:duos")]
        )
        keyboard.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
        await _render_screen(
            update,
            context,
            "Select a duo to view its full info & participants (or use /duo <duo_id>):",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    duo_id = _parse_positive_int(args[0], strip_hash=True)
    if duo_id is None or len(args) > 1:
        await _render_screen(
            update,
            context,
            "Usage: /duo <duo_id>",
            reply_markup=_menu_button_markup(),
        )
        return
    await _send_duo_details(update, context, store, duo_id, user_id)


async def duo_view_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle duo:view:<duo_id> and duo:join:<duo_id> inline callbacks."""
    query = update.callback_query
    if not query:
        return
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "duo":
        await query.answer("Invalid duo action.", show_alert=True)
        return
    action, id_str = parts[1], parts[2]
    duo_id = _parse_positive_int(id_str)
    if duo_id is None:
        await query.answer("Invalid duo ID.", show_alert=True)
        return
    store = _store(context)
    user_id = update.effective_user.id if update.effective_user else None

    if action == "view":
        await query.answer()
        await _send_duo_details(update, context, store, duo_id, user_id)
        return

    if action == "join":
        if user_id is None or not store.is_registered(user_id):
            await query.answer("Please register first with /register.", show_alert=True)
            return
        await _process_join_duo_request(update, context, store, user_id, duo_id, query=query)
        return

    await query.answer("Invalid duo action.", show_alert=True)


async def _process_join_duo_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    store: LeagueStore,
    user_id: int,
    duo_id: int,
    *,
    query: Any = None,
) -> None:
    try:
        req_id = store.create_duo_join_request(duo_id, user_id)
    except ValueError as exc:
        err = str(exc)
        if err == "already_in_duo":
            msg = "You are already in a duo. Leave your current duo first with /leaveduo."
        elif err == "duo_not_found":
            msg = f"Duo #{duo_id} not found."
        elif err == "duo_full":
            msg = f"Duo #{duo_id} is already full (2/2) and cannot accept join requests."
        elif err == "already_pending":
            msg = f"You already have a pending join request for Duo #{duo_id}."
        else:
            msg = "Please register first with /register."
        if query is not None:
            await query.answer(msg[:190], show_alert=True)
            await _send_duo_details(update, context, store, duo_id, user_id)
        else:
            await _render_screen(
                update, context, msg, reply_markup=_menu_button_markup()
            )
        return

    duo = store.get_duo(duo_id)
    student = store.get_student(user_id)
    requester_label = (
        f"{student['full_name']} (@{student['username']})"
        if (student and student["username"])
        else (str(student["full_name"]) if student else f"ID {user_id}")
    )
    _log_action(
        update,
        context,
        "request_join_duo",
        target_type="duo",
        target_id=duo_id,
        details=f"Join request #{req_id} for Duo #{duo_id} '{duo.name if duo else ''}'",
    )
    if query is not None:
        await query.answer("Join request sent to the duo creator!")

    if duo is not None:
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "Approve ✅", callback_data=f"duoreq:approve:{req_id}"
                    ),
                    InlineKeyboardButton(
                        "Reject ❌", callback_data=f"duoreq:reject:{req_id}"
                    ),
                ]
            ]
        )
        try:
            await context.bot.send_message(
                chat_id=duo.creator_id,
                text=(
                    f"📩 New Duo Join Request #{req_id}\n"
                    f"Duo: #{duo.id} {duo.name}\n"
                    f"Climber: {requester_label}\n\n"
                    "Tap Approve ✅ below to add them to your duo, or Reject ❌:"
                ),
                reply_markup=kb,
            )
        except Exception:
            LOGGER.warning("Could not send duo join request to creator %s", duo.creator_id)

    await _send_duo_details(update, context, store, duo_id, user_id)


async def join_duo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a request to join an open duo via /joinduo <duo_id>."""
    if not update.effective_user or not update.effective_message:
        return
    store = _store(context)
    user_id = update.effective_user.id
    if not store.is_registered(user_id):
        await _render_screen(
            update,
            context,
            "Please register first with /register.",
            reply_markup=_menu_button_markup(),
        )
        return
    if not context.args or len(context.args) != 1:
        await _render_screen(
            update,
            context,
            "Usage: /joinduo <duo_id>",
            reply_markup=_menu_button_markup(),
        )
        return
    duo_id = _parse_positive_int(context.args[0], strip_hash=True)
    if duo_id is None:
        await _render_screen(
            update,
            context,
            "Usage: /joinduo <duo_id>",
            reply_markup=_menu_button_markup(),
        )
        return
    await _process_join_duo_request(update, context, store, user_id, duo_id)


async def duoreq_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Approve/Reject callbacks (duoreq:(approve|reject):<req_id>) from the duo creator."""
    query = update.callback_query
    if not query or not update.effective_user:
        return
    parts = (query.data or "").split(":")
    if len(parts) != 3 or parts[0] != "duoreq" or parts[1] not in {"approve", "reject"}:
        await query.answer("Invalid request action.", show_alert=True)
        return
    action, req_id_str = parts[1], parts[2]
    req_id = _parse_positive_int(req_id_str)
    if req_id is None:
        await query.answer("Invalid request ID.", show_alert=True)
        return

    store = _store(context)
    user_id = update.effective_user.id
    status = "approved" if action == "approve" else "rejected"
    reviewed, err = store.review_duo_join_request(req_id, user_id, status)
    if err is not None or reviewed is None:
        err_map = {
            "not_pending": "This join request was already reviewed.",
            "duo_not_found": "Duo no longer exists.",
            "not_creator": "Only the duo creator can approve or reject join requests.",
            "duo_full": "This duo is already full (2/2).",
            "requester_already_in_duo": "That climber has already joined another duo.",
        }
        await query.answer(err_map.get(err or "", "Unable to review request."), show_alert=True)
        return

    duo_id = int(reviewed["duo_id"])
    duo_name = str(reviewed["duo_name"])
    requester_id = int(reviewed["requester_id"])
    requester_name = str(reviewed["requester_full_name"])
    _log_action(
        update,
        context,
        "approve_duo_request" if status == "approved" else "reject_duo_request",
        target_type="duo",
        target_id=duo_id,
        details=f"Duo #{duo_id} '{duo_name}' join request #{req_id} from {requester_name} {status}",
    )
    await query.answer(f"Join request {status}!")

    decision_label = "APPROVED ✅" if status == "approved" else "REJECTED ❌"
    current_text = getattr(query.message, "text", "") or ""
    if "New Duo Join Request" in current_text:
        try:
            await query.edit_message_text(
                text=f"{current_text}\n\nDecision: {decision_label}",
                reply_markup=_with_menu_button(
                    InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    f"👥 View Duo #{duo_id}",
                                    callback_data=f"duo:view:{duo_id}",
                                )
                            ]
                        ]
                    )
                ),
            )
        except Exception:
            pass
    else:
        await _send_duo_details(update, context, store, duo_id, user_id)

    notif = (
        f"🎉 Your request to join Duo #{duo_id} '{duo_name}' was approved! You are now duo partners."
        if status == "approved"
        else f"❌ Your request to join Duo #{duo_id} '{duo_name}' was declined."
    )
    try:
        await context.bot.send_message(
            chat_id=requester_id,
            text=notif,
            reply_markup=_menu_button_markup(),
        )
    except Exception:
        LOGGER.warning("Could not notify requester %s about duo join review", requester_id)


# ---------------------------------------------------------------------------
# Creating a Duo (/createduo)
# ---------------------------------------------------------------------------


async def _finish_create_duo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    raw_name: str,
) -> int:
    store = _store(context)
    name = _sanitize_single_line(raw_name)
    if not name:
        await _render_screen(
            update,
            context,
            "Please enter a valid non-empty duo name, or /cancel.",
            reply_markup=_nav_markup(cancel_cb="createduo:cancel"),
        )
        return CREATEDUO_NAME
    try:
        duo_id = store.create_duo(user_id, name)
    except ValueError as exc:
        _clear_conversation_data(context)
        if str(exc) == "already_in_duo":
            msg = "You are already in a duo! Use /leaveduo first if you want to create a new duo."
        else:
            msg = "Could not create duo. Please make sure you are registered with /register."
        await _render_screen(update, context, msg, reply_markup=_menu_button_markup())
        return ConversationHandler.END

    _clear_conversation_data(context)
    _log_action(
        update,
        context,
        "create_duo",
        target_type="duo",
        target_id=duo_id,
        details=f"Created Duo #{duo_id} '{name}'",
    )
    kb = _with_menu_button(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"🔎 View Duo #{duo_id}", callback_data=f"duo:view:{duo_id}"
                    ),
                    InlineKeyboardButton("👥 All Duos", callback_data="gui:cmd:duos"),
                ]
            ]
        )
    )
    await _render_screen(
        update,
        context,
        f"✅ Duo #{duo_id} '{name}' created! Other climbers can now request to join your duo via /duos or /duo {duo_id}.",
        reply_markup=kb,
        track=False,
    )
    return ConversationHandler.END


async def create_duo_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start /createduo [name] interactively or immediately if a name argument is provided."""
    if not update.effective_user:
        return ConversationHandler.END
    _clear_conversation_data(context)
    store = _store(context)
    user_id = update.effective_user.id
    if not store.is_registered(user_id):
        await _render_screen(
            update,
            context,
            "Please register first with /register.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    existing_duo = store.get_student_duo(user_id)
    if existing_duo is not None:
        await _render_screen(
            update,
            context,
            f"You are already in Duo #{existing_duo.id} '{existing_duo.name}'. Use /leaveduo first if you want to create a new duo.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    raw_args = " ".join(context.args) if context.args else ""
    if raw_args.strip():
        return await _finish_create_duo(update, context, user_id, raw_args)

    await _render_screen(
        update,
        context,
        "👥 Creating a new Duo (team of 2 climbers).\nWhat name would you like for your duo? (or /cancel)",
        reply_markup=_nav_markup(cancel_cb="createduo:cancel"),
    )
    return CREATEDUO_NAME


async def createduo_name_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Receive duo name during CREATEDUO_NAME."""
    if not update.effective_user or not update.effective_message:
        return ConversationHandler.END
    return await _finish_create_duo(
        update, context, update.effective_user.id, update.effective_message.text or ""
    )


async def createduo_cancel_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Cancel /createduo via inline button."""
    _clear_conversation_data(context)
    if update.callback_query:
        await update.callback_query.answer("Cancelled.")
    await _render_screen(
        update, context, "Cancelled.", reply_markup=_menu_button_markup()
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Leaving a Duo (/leaveduo) with sole-member deletion warning
# ---------------------------------------------------------------------------


async def leave_duo_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Prompt confirmation before leaving a duo, warning if leaving will delete a 1-member duo."""
    if not update.effective_user:
        return ConversationHandler.END
    _clear_conversation_data(context)
    store = _store(context)
    user_id = update.effective_user.id
    if not store.is_registered(user_id):
        await _render_screen(
            update,
            context,
            "Please register first with /register.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    duo = store.get_student_duo(user_id)
    if duo is None:
        await _render_screen(
            update,
            context,
            "You are not currently in any duo.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    context.user_data["leaveduo_id"] = duo.id
    if duo.member_count <= 1:
        prompt = (
            f"⚠️ Warning: You are the only climber in Duo #{duo.id} '{duo.name}'.\n"
            "If you leave, this duo will be automatically and permanently deleted!\n\n"
            f"Are you sure you want to leave and delete '{duo.name}'?"
        )
        confirm_label = "🗑️ Confirm Leave & Delete Duo"
    else:
        prompt = (
            f"🚪 Are you sure you want to leave Duo #{duo.id} '{duo.name}'?\n"
            "Your partner will remain in the duo and it will reopen (1/2)."
        )
        confirm_label = "🚪 Confirm Leave Duo"

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(confirm_label, callback_data="leaveduo:confirm")],
            [InlineKeyboardButton("Cancel ❌", callback_data="leaveduo:cancel")],
        ]
    )
    await _render_screen(update, context, prompt, reply_markup=kb)
    return LEAVEDUO_CONFIRM


async def leaveduo_confirm_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle confirm or cancel in LEAVEDUO_CONFIRM."""
    query = update.callback_query
    if not query or not update.effective_user:
        return ConversationHandler.END
    data = query.data or ""
    if data == "leaveduo:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data != "leaveduo:confirm":
        await query.answer("Invalid option.", show_alert=True)
        return LEAVEDUO_CONFIRM

    _clear_conversation_data(context)
    store = _store(context)
    user_id = update.effective_user.id
    result = store.leave_duo(user_id)
    if result is None:
        await query.answer("You are not in a duo.", show_alert=True)
        await _render_screen(
            update,
            context,
            "You are not currently in any duo.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    duo: Duo = result["duo"]
    deleted_duo: bool = result["deleted_duo"]
    rem_id: Optional[int] = result["remaining_member_id"]
    _log_action(
        update,
        context,
        "leave_duo",
        target_type="duo",
        target_id=duo.id,
        details=f"Left Duo #{duo.id} '{duo.name}'"
        + (" (duo auto-deleted as sole member)" if deleted_duo else ""),
    )
    await query.answer("Left duo.")
    if deleted_duo:
        msg = (
            f"🗑️ You left Duo #{duo.id} '{duo.name}'. "
            "Because you were the only member, the duo has been automatically deleted."
        )
    else:
        msg = f"✅ You have left Duo #{duo.id} '{duo.name}'."
        if rem_id is not None:
            try:
                await context.bot.send_message(
                    chat_id=rem_id,
                    text=f"ℹ️ Your partner left Duo #{duo.id} '{duo.name}'. Your duo is now open (1/2) for a new partner.",
                    reply_markup=_menu_button_markup(),
                )
            except Exception:
                LOGGER.debug("Could not notify remaining duo partner %s", rem_id)

    await _render_screen(
        update,
        context,
        msg,
        reply_markup=_duos_list_markup(store, user_id),
        track=False,
    )
    return ConversationHandler.END
