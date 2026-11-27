"""Shared constants, state identifiers, input parsers, role checks, and Telegram helpers."""

from __future__ import annotations

import os
import re
import sqlite3
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional, Sequence

from telegram import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes, filters

if TYPE_CHECKING:
    from store import LeagueStore

(
    REGISTER_NAME,
    REGISTER_USERNAME,
    REGISTER_EMAIL,
    REGISTER_CONFIRM,
    EDITPROFILE_MENU,
    EDITPROFILE_NAME,
    EDITPROFILE_USERNAME,
    EDITPROFILE_EMAIL,
    EDITPROFILE_CONFIRM,
    SUBMIT_ROUTE,
    SUBMIT_PROOF,
    ADDROUTE_CATEGORY,
    ADDROUTE_NAME,
    ADDROUTE_POINTS,
    ADDROUTE_DURATION,
    ADDROUTE_ZONE,
    ADDROUTE_PHOTOS,
    EDITROUTE_SELECT,
    EDITROUTE_MENU,
    EDITROUTE_NAME,
    EDITROUTE_CATEGORY,
    EDITROUTE_POINTS,
    EDITROUTE_DURATION,
    EDITROUTE_ZONE,
    EDITROUTE_PHOTOS,
    EDITROUTE_DELETE_CONFIRM,
    REVIEW_REJECT_REASON,
    GUI_PROMPT_INPUT,
    SUBMIT_CHALLENGE,
    SUBMIT_CHALLENGE_PROOF,
    ADDCHALLENGE_NAME,
    ADDCHALLENGE_DESCRIPTION,
    ADDCHALLENGE_POINTS,
    ADDCHALLENGE_PHOTOS,
    EDITCHALLENGE_SELECT,
    EDITCHALLENGE_MENU,
    EDITCHALLENGE_NAME,
    EDITCHALLENGE_DESCRIPTION,
    EDITCHALLENGE_POINTS,
    EDITCHALLENGE_PHOTOS,
    EDITCHALLENGE_DELETE_CONFIRM,
    CHALLENGE_REVIEW_REJECT_REASON,
    ADDROUTESETTER_INPUT,
    REGISTER_LEVEL,
    REGISTER_ARKOSE,
    EDITPROFILE_LEVEL,
    EDITPROFILE_ARKOSE,
    EDITPROFILE_PRIVACY,
    CREATEDUO_NAME,
    LEAVEDUO_CONFIRM,
    ADJUSTPOINTS_USER,
    ADJUSTPOINTS_DELTA,
    ADJUSTPOINTS_REASON,
    SUBMIT_HOLIDAY_PROOF,
    HOLIDAY_REVIEW_REJECT_REASON,
) = range(55)

DEFAULT_ROUTE_ACTIVE_DAYS = 20
MAX_ROUTE_ACTIVE_DAYS = 36500

DEFAULT_STREAK_BASE_POINTS = 10
DEFAULT_DUO_WEEKLY_BONUS_POINTS = 15
DEFAULT_HOLIDAY_CLIMB_POINTS = 20
FOUR_DAY_PERIOD_SECONDS = 4 * 86400
WEEK_PERIOD_SECONDS = 7 * 86400

CLIMBING_LEVEL_PRESETS: tuple[str, ...] = (
    "Yellow",
    "Green",
    "Blue",
    "Red",
    "Black",
    "Purple",
    "5a-5c",
    "6a-6c",
    "7a+",
)

ROUTE_CATEGORIES: tuple[str, ...] = ("Arkose", "ENSTA gym", "Pan", "Outdoors")
_CATEGORY_ALIASES: dict[str, str] = {
    "arkose": "Arkose",
    "ensta gym": "ENSTA gym",
    "ensta": "ENSTA gym",
    "ensta_gym": "ENSTA gym",
    "enstagym": "ENSTA gym",
    "pan": "Pan",
    "outdoors": "Outdoors",
    "outdoor": "Outdoors",
}

MAX_TELEGRAM_CAPTION_LENGTH = 1024
MAX_MEDIA_GROUP_SIZE = 10
MAX_TELEGRAM_MESSAGE_LENGTH = 4096
SAFE_MESSAGE_CHUNK_LENGTH = 4000
SQLITE_MAX_INT = 9_223_372_036_854_775_807

_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*@polytechnique\.edu$",
    re.IGNORECASE,
)
MSG_COMMAND_FILTER = filters.UpdateType.MESSAGE

_CONVERSATION_DATA_KEYS = (
    "route_id",
    "challenge_id",
    "full_name",
    "username",
    "email",
    "level",
    "arkose_link",
    "reg_level_from_confirm",
    "reg_arkose_from_confirm",
    "editprof_full_name",
    "editprof_username",
    "editprof_email",
    "editprof_level",
    "editprof_arkose_link",
    "editprof_pub_full_name",
    "editprof_pub_email",
    "editprof_pub_level",
    "editprof_pub_arkose",
    "editprof_pub_history",
    "addroute_category",
    "addroute_name",
    "addroute_points",
    "addroute_active_days",
    "addroute_zone_points",
    "addroute_photos",
    "editroute_id",
    "editroute_photo_count",
    "addchallenge_name",
    "addchallenge_description",
    "addchallenge_points",
    "addchallenge_photos",
    "editchallenge_id",
    "editchallenge_photo_count",
    "review_submission_id",
    "review_card_chat_id",
    "review_card_message_id",
    "review_card_is_caption",
    "review_card_base_text",
    "challenge_review_submission_id",
    "challenge_review_card_chat_id",
    "challenge_review_card_message_id",
    "challenge_review_card_is_caption",
    "challenge_review_card_base_text",
    "holiday_review_submission_id",
    "holiday_review_card_chat_id",
    "holiday_review_card_message_id",
    "holiday_review_card_is_caption",
    "holiday_review_card_base_text",
    "adjustpoints_target_id",
    "adjustpoints_delta",
    "leaveduo_id",
    "gui_action",
)


def _parse_positive_int(raw: str, *, strip_hash: bool = False) -> Optional[int]:
    """Parses a positive ASCII integer fitting within SQLite's 64-bit signed range."""
    cleaned = raw.strip()
    if strip_hash:
        cleaned = cleaned.lstrip("#")
    if not cleaned or not cleaned.isascii() or not cleaned.isdigit():
        return None
    value = int(cleaned)
    if value <= 0 or value > SQLITE_MAX_INT:
        return None
    return value


def _is_valid_email(email: str) -> bool:
    """Validates that the email is a well-formed @polytechnique.edu address."""
    return bool(_EMAIL_RE.fullmatch(email.strip()))


def _sanitize_single_line(text: str) -> str:
    return " ".join(text.split())


def normalize_route_category(raw: str) -> Optional[str]:
    """Normalizes a route category string to one of ROUTE_CATEGORIES, or None."""
    return _CATEGORY_ALIASES.get(_sanitize_single_line(raw).lower())


def _compute_competition_ranks(rows: Sequence[sqlite3.Row]) -> list[tuple[int, sqlite3.Row]]:
    """Assigns standard competition ranks (1, 1, 3) for identical (points, tops, challenges)."""
    ranked: list[tuple[int, sqlite3.Row]] = []
    prev_score: Optional[tuple[int, int, int]] = None
    current_rank = 0
    for idx, row in enumerate(rows, 1):
        challenges = int(row["challenges"]) if "challenges" in row.keys() else 0
        score = (int(row["points"]), int(row["tops"]), challenges)
        if score != prev_score:
            current_rank = idx
            prev_score = score
        ranked.append((current_rank, row))
    return ranked


def _menu_button_markup() -> InlineKeyboardMarkup:
    """Returns a single-button inline keyboard that opens the role-based GUI menu."""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")]]
    )


def _with_menu_button(
    markup: Optional[InlineKeyboardMarkup] = None,
) -> InlineKeyboardMarkup:
    """Appends the '📋 Open Menu' button row to an existing inline keyboard (or creates one)."""
    if markup is None:
        return _menu_button_markup()
    rows = [list(row) for row in markup.inline_keyboard]
    rows.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
    return InlineKeyboardMarkup(rows)


def _post_review_nav_markup(store: LeagueStore) -> InlineKeyboardMarkup:
    """Return quick next-pending / pending-list navigation buttons after reviewing a submission."""
    pending_holiday = getattr(store, "pending_holiday_submissions", None)
    holiday_cnt = len(pending_holiday()) if callable(pending_holiday) else 0
    remaining = (
        len(store.pending_submissions())
        + len(store.pending_challenge_submissions())
        + holiday_cnt
    )
    if remaining > 0:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"⏭️ Next Pending ({remaining} left)",
                        callback_data="pending:next",
                    ),
                    InlineKeyboardButton("📋 Pending List", callback_data="pending:page:0"),
                ],
                [InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")],
            ]
        )
    return _menu_button_markup()


def _nav_row(
    back_cb: Optional[str] = None, cancel_cb: Optional[str] = None
) -> list[InlineKeyboardButton]:
    """Build a standard Back / Cancel inline button row."""
    row: list[InlineKeyboardButton] = []
    if back_cb:
        row.append(InlineKeyboardButton("⬅️ Back", callback_data=back_cb))
    if cancel_cb:
        row.append(InlineKeyboardButton("Cancel ❌", callback_data=cancel_cb))
    return row


def _nav_markup(
    back_cb: Optional[str] = None, cancel_cb: Optional[str] = None
) -> InlineKeyboardMarkup:
    """Build a single-row inline keyboard with Back and/or Cancel buttons."""
    return InlineKeyboardMarkup([_nav_row(back_cb=back_cb, cancel_cb=cancel_cb)])


def _is_media_message(message: Any) -> bool:
    """Return True if message carries media/caption and cannot be edited with edit_message_text."""
    if message is None:
        return False
    return bool(
        getattr(message, "caption", None) is not None
        or getattr(message, "photo", None)
        or getattr(message, "video", None)
        or getattr(message, "document", None)
        or getattr(message, "animation", None)
        or getattr(message, "video_note", None)
    )


def _split_text_chunks(text: str) -> list[str]:
    """Split text cleanly into chunks fitting under Telegram's 4096-character limit."""
    if len(text) <= MAX_TELEGRAM_MESSAGE_LENGTH:
        return [text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines():
        if len(line) > SAFE_MESSAGE_CHUNK_LENGTH:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            for start_idx in range(0, len(line), SAFE_MESSAGE_CHUNK_LENGTH):
                chunks.append(line[start_idx : start_idx + SAFE_MESSAGE_CHUNK_LENGTH])
            continue

        added_len = len(line) + (1 if current_lines else 0)
        if current_len + added_len > SAFE_MESSAGE_CHUNK_LENGTH:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


def _track_ui_message(
    context: ContextTypes.DEFAULT_TYPE,
    sent_msg: Any,
    *,
    fallback_chat_id: Optional[int] = None,
    track: bool = True,
) -> None:
    """Record or clear the active ephemeral UI message for single-message substitution."""
    user_data = getattr(context, "user_data", None)
    if not isinstance(user_data, dict):
        return
    if not track:
        user_data.pop("_ui_msg", None)
        return
    msg_id = getattr(sent_msg, "message_id", None)
    chat_obj = getattr(sent_msg, "chat", None)
    chat_id = getattr(chat_obj, "id", None)
    if not isinstance(chat_id, int):
        chat_id = fallback_chat_id
    if isinstance(chat_id, int) and isinstance(msg_id, int):
        user_data["_ui_msg"] = (chat_id, msg_id)


def _track_ui_aux_messages(
    context: ContextTypes.DEFAULT_TYPE,
    sent_messages: Any,
    *,
    fallback_chat_id: Optional[int] = None,
) -> None:
    """Record auxiliary media messages (e.g. route/challenge pictures) to delete on next screen."""
    user_data = getattr(context, "user_data", None)
    if not isinstance(user_data, dict) or sent_messages is None:
        return
    items = (
        list(sent_messages)
        if isinstance(sent_messages, (list, tuple))
        else [sent_messages]
    )
    aux_list = user_data.get("_ui_aux_msgs")
    if not isinstance(aux_list, list):
        aux_list = []
        user_data["_ui_aux_msgs"] = aux_list
    for sent in items:
        msg_id = getattr(sent, "message_id", None)
        chat_obj = getattr(sent, "chat", None)
        chat_id = getattr(chat_obj, "id", None)
        if not isinstance(chat_id, int):
            chat_id = fallback_chat_id
        if isinstance(chat_id, int) and isinstance(msg_id, int):
            aux_list.append((chat_id, msg_id))


async def _delete_tracked_ui_message(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: Optional[int],
    *,
    exclude_message_id: Optional[int] = None,
) -> None:
    """Best-effort delete (or strip buttons from) the previously tracked ephemeral UI message & aux media."""
    user_data = getattr(context, "user_data", None)
    if not isinstance(user_data, dict):
        return
    bot = getattr(context, "bot", None)

    aux_msgs = user_data.pop("_ui_aux_msgs", None)
    if isinstance(aux_msgs, list) and bot is not None:
        for entry in aux_msgs:
            if not isinstance(entry, tuple) or len(entry) != 2:
                continue
            aux_chat_id, aux_msg_id = entry
            if not isinstance(aux_chat_id, int) or not isinstance(aux_msg_id, int):
                continue
            if chat_id is not None and aux_chat_id != chat_id:
                continue
            if exclude_message_id is not None and aux_msg_id == exclude_message_id:
                continue
            try:
                await bot.delete_message(chat_id=aux_chat_id, message_id=aux_msg_id)
            except Exception:
                pass

    prev = user_data.pop("_ui_msg", None)
    if not isinstance(prev, tuple) or len(prev) != 2:
        return
    prev_chat_id, prev_msg_id = prev
    if not isinstance(prev_chat_id, int) or not isinstance(prev_msg_id, int):
        return
    if chat_id is not None and prev_chat_id != chat_id:
        return
    if exclude_message_id is not None and prev_msg_id == exclude_message_id:
        return
    if bot is None:
        return
    try:
        await bot.delete_message(chat_id=prev_chat_id, message_id=prev_msg_id)
    except Exception:
        try:
            await bot.edit_message_reply_markup(
                chat_id=prev_chat_id, message_id=prev_msg_id, reply_markup=None
            )
        except Exception:
            pass


async def _prepare_media_reply(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Clean up the active picker/UI message before sending a fresh media + caption/text response."""
    raw_query = getattr(update, "callback_query", None)
    query = raw_query if isinstance(raw_query, CallbackQuery) else None
    if query is not None and query.message is not None:
        qmsg = query.message
        chat_id = getattr(getattr(qmsg, "chat", None), "id", None)
        msg_id = getattr(qmsg, "message_id", None)
        await _delete_tracked_ui_message(
            context,
            chat_id if isinstance(chat_id, int) else None,
            exclude_message_id=msg_id if isinstance(msg_id, int) else None,
        )
        if not _is_media_message(qmsg):
            try:
                await qmsg.delete()
            except Exception:
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
    elif update.effective_message is not None:
        chat_id = getattr(getattr(update.effective_message, "chat", None), "id", None)
        await _delete_tracked_ui_message(
            context, chat_id if isinstance(chat_id, int) else None
        )


async def _render_screen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    parse_mode: Optional[str] = None,
    track: bool = True,
    delete_previous: bool = True,
    force_new: bool = False,
) -> Any:
    """Render a bot screen: edit in place on text callbacks, or replace previous UI msg on commands/input."""
    chunks = _split_text_chunks(text)
    final_kwargs: dict[str, Any] = {}
    if reply_markup is not None:
        final_kwargs["reply_markup"] = reply_markup
    if parse_mode is not None:
        final_kwargs["parse_mode"] = parse_mode
    non_final_kwargs: dict[str, Any] = {}
    if parse_mode is not None:
        non_final_kwargs["parse_mode"] = parse_mode

    raw_query = getattr(update, "callback_query", None)
    query = raw_query if isinstance(raw_query, CallbackQuery) else None

    if query is not None and query.message is not None and not force_new:
        qmsg = query.message
        chat_id = getattr(getattr(qmsg, "chat", None), "id", None)
        chat_id_int = chat_id if isinstance(chat_id, int) else None
        msg_id = getattr(qmsg, "message_id", None)
        msg_id_int = msg_id if isinstance(msg_id, int) else None

        if not _is_media_message(qmsg):
            if delete_previous:
                await _delete_tracked_ui_message(
                    context, chat_id_int, exclude_message_id=msg_id_int
                )
            if len(chunks) == 1:
                try:
                    edited = await query.edit_message_text(chunks[0], **final_kwargs)
                    _track_ui_message(
                        context, qmsg, fallback_chat_id=chat_id_int, track=track
                    )
                    return edited
                except BadRequest as exc:
                    if "message is not modified" in str(exc).lower():
                        _track_ui_message(
                            context, qmsg, fallback_chat_id=chat_id_int, track=track
                        )
                        return qmsg
                except Exception:
                    pass
            else:
                try:
                    await query.edit_message_text(chunks[0], **non_final_kwargs)
                    last_sent: Any = qmsg
                    for idx, chunk in enumerate(chunks[1:], 1):
                        kw = final_kwargs if idx == len(chunks) - 1 else non_final_kwargs
                        last_sent = await qmsg.reply_text(chunk, **kw)
                    _track_ui_message(
                        context, last_sent, fallback_chat_id=chat_id_int, track=track
                    )
                    return last_sent
                except Exception:
                    pass
        else:
            # Clicked button on a media/video card: preserve the media card and open a fresh text message.
            if delete_previous:
                await _delete_tracked_ui_message(
                    context, chat_id_int, exclude_message_id=msg_id_int
                )

        last_sent = None
        for idx, chunk in enumerate(chunks):
            kw = final_kwargs if idx == len(chunks) - 1 else non_final_kwargs
            last_sent = await qmsg.reply_text(chunk, **kw)
        _track_ui_message(
            context, last_sent, fallback_chat_id=chat_id_int, track=track
        )
        return last_sent

    message = update.effective_message
    if message is None:
        return None
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    chat_id_int = chat_id if isinstance(chat_id, int) else None
    if delete_previous:
        await _delete_tracked_ui_message(context, chat_id_int)

    last_sent = None
    for idx, chunk in enumerate(chunks):
        kw = final_kwargs if idx == len(chunks) - 1 else non_final_kwargs
        last_sent = await message.reply_text(chunk, **kw)
    _track_ui_message(context, last_sent, fallback_chat_id=chat_id_int, track=track)
    return last_sent


async def _reply_chunked(message: Any, text: str, **kwargs: Any) -> Any:
    """Sends a potentially long message split cleanly under Telegram's 4096-char limit."""
    chunks = _split_text_chunks(text)
    if len(chunks) == 1:
        return await message.reply_text(chunks[0], **kwargs)

    non_final_kwargs = {k: v for k, v in kwargs.items() if k != "reply_markup"}
    last_sent: Any = None
    for idx, chunk in enumerate(chunks):
        chunk_kwargs = kwargs if idx == len(chunks) - 1 else non_final_kwargs
        last_sent = await message.reply_text(chunk, **chunk_kwargs)
    return last_sent


def _store(context: ContextTypes.DEFAULT_TYPE) -> LeagueStore:
    return context.application.bot_data["store"]


def _parse_id_env(var_name: str) -> set[int]:
    ids: set[int] = set()
    for value in os.getenv(var_name, "").split(","):
        parsed = _parse_positive_int(value)
        if parsed is not None:
            ids.add(parsed)
    return ids


def _admin_ids() -> set[int]:
    return _parse_id_env("ADMIN_IDS")


def _is_admin(update: Update) -> bool:
    return bool(update.effective_user and update.effective_user.id in _admin_ids())


def _is_routesetter(
    update: Update, context: Optional[ContextTypes.DEFAULT_TYPE] = None
) -> bool:
    """Returns True if the user is a routesetter in SQLite."""
    if not update.effective_user or context is None:
        return False
    uid = update.effective_user.id
    try:
        return _store(context).is_routesetter(uid)
    except Exception:
        return False


def _actor_display_name(
    update: Update, context: Optional[ContextTypes.DEFAULT_TYPE] = None
) -> Optional[str]:
    """Returns a human-readable display name for the acting user."""
    user = getattr(update, "effective_user", None)
    if user is None:
        return None
    uid = int(user.id)
    if context is not None:
        try:
            student = _store(context).get_student(uid)
            if student is not None:
                name = str(student["full_name"])
                if student["username"]:
                    return f"{name} (@{student['username']})"
                return name
        except Exception:
            pass
    full_name = getattr(user, "full_name", None) or getattr(user, "first_name", None)
    tg_username = getattr(user, "username", None)
    if full_name:
        return f"{full_name} (@{tg_username})" if tg_username else str(full_name)
    if tg_username:
        return f"@{tg_username}"
    return f"ID {uid}"


def _can_manage_routes(
    update: Update, context: Optional[ContextTypes.DEFAULT_TYPE] = None
) -> bool:
    """Returns True if the user is either a routesetter or an admin."""
    return _is_admin(update) or _is_routesetter(update, context)


def _is_registered(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True if the effective user is registered in the students table."""
    return bool(
        update.effective_user and _store(context).is_registered(update.effective_user.id)
    )


def _effective_actor_role(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    """Returns the highest effective role of the user for audit logging."""
    if _is_admin(update):
        return "admin"
    if _is_routesetter(update, context):
        return "routesetter"
    if _is_registered(update, context):
        return "climber"
    return "unregistered"


def _log_action(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    action: str,
    *,
    target_type: Optional[str] = None,
    target_id: Optional[int] = None,
    details: Optional[str] = None,
    role_override: Optional[str] = None,
) -> None:
    """Record an auditable user action in SQLite without disrupting handler execution."""
    user = getattr(update, "effective_user", None)
    if user is None:
        return
    try:
        store = _store(context)
        uid = int(user.id)
        student = store.get_student(uid)
        if student is not None:
            actor_name = str(student["full_name"])
            if student["username"]:
                actor_name = f"{actor_name} (@{student['username']})"
        else:
            actor_name = (
                getattr(user, "full_name", None)
                or getattr(user, "first_name", None)
                or str(uid)
            )
        role = role_override or _effective_actor_role(update, context)
        store.add_audit_log(
            actor_id=uid,
            actor_name=actor_name,
            actor_role=role,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details,
        )
    except Exception:
        pass


def _unregistered_menu_rows() -> list[list[InlineKeyboardButton]]:
    """Inline button rows for unregistered users (without climber-only actions)."""
    return [
        [
            InlineKeyboardButton("📝 Register", callback_data="gui:cmd:register"),
        ],
        [
            InlineKeyboardButton("🧗 Routes", callback_data="gui:cmd:routes"),
            InlineKeyboardButton("🔍 Route Info", callback_data="gui:cmd:route"),
        ],
        [
            InlineKeyboardButton("🎯 Challenges", callback_data="gui:cmd:challenges"),
            InlineKeyboardButton("🔎 Challenge Info", callback_data="gui:cmd:challenge"),
        ],
        [
            InlineKeyboardButton("🏆 Leaderboard", callback_data="gui:cmd:leaderboard"),
            InlineKeyboardButton("🪪 My Role", callback_data="gui:cmd:role"),
        ],
        [
            InlineKeyboardButton("📖 Rules", callback_data="gui:cmd:rules"),
            InlineKeyboardButton("⌨️ Commands", callback_data="gui:cmd:commands"),
        ],
    ]


def _unregistered_menu_keyboard() -> InlineKeyboardMarkup:
    """GUI menu shown to unregistered users (without climber-only actions)."""
    return InlineKeyboardMarkup(_unregistered_menu_rows())


def _climber_menu_rows() -> list[list[InlineKeyboardButton]]:
    """Inline button rows for registered Climbers (without the Register option)."""
    return [
        [
            InlineKeyboardButton("🧗 Routes", callback_data="gui:cmd:routes"),
            InlineKeyboardButton("🔍 Route Info", callback_data="gui:cmd:route"),
        ],
        [
            InlineKeyboardButton("🎯 Challenges", callback_data="gui:cmd:challenges"),
            InlineKeyboardButton("🔎 Challenge Info", callback_data="gui:cmd:challenge"),
        ],
        [
            InlineKeyboardButton("👥 Duos", callback_data="gui:cmd:duos"),
            InlineKeyboardButton("🔎 Duo Info", callback_data="gui:cmd:duo"),
        ],
        [
            InlineKeyboardButton("🎥 Submit Route", callback_data="gui:cmd:submit"),
            InlineKeyboardButton("🎬 Submit Challenge", callback_data="gui:cmd:submitchallenge"),
        ],
        [
            InlineKeyboardButton("🏖️ Holiday Climb", callback_data="gui:cmd:submitholiday"),
            InlineKeyboardButton("↩️ Withdraw", callback_data="gui:cmd:withdraw"),
        ],
        [
            InlineKeyboardButton("🏆 Leaderboard", callback_data="gui:cmd:leaderboard"),
            InlineKeyboardButton("👥 Climber Profiles", callback_data="gui:cmd:profiles"),
        ],
        [
            InlineKeyboardButton("👤 My Profile", callback_data="gui:cmd:profile"),
            InlineKeyboardButton("✏️ Edit Profile", callback_data="gui:cmd:editprofile"),
        ],
        [
            InlineKeyboardButton("🪪 My Role", callback_data="gui:cmd:role"),
            InlineKeyboardButton("📖 Rules", callback_data="gui:cmd:rules"),
            InlineKeyboardButton("⌨️ Commands", callback_data="gui:cmd:commands"),
        ],
    ]


def _climber_menu_keyboard() -> InlineKeyboardMarkup:
    """GUI menu shown to registered Climbers (without the Register option)."""
    return InlineKeyboardMarkup(_climber_menu_rows())


def _routesetter_menu_rows() -> list[list[InlineKeyboardButton]]:
    """Inline button rows for Routesetters and Admins."""
    return [
        [
            InlineKeyboardButton("➕ Add Route", callback_data="gui:cmd:addroute"),
            InlineKeyboardButton("✏️ Edit Route", callback_data="gui:cmd:editroute"),
        ],
        [
            InlineKeyboardButton("➕ Add Challenge", callback_data="gui:cmd:addchallenge"),
            InlineKeyboardButton("✏️ Edit Challenge", callback_data="gui:cmd:editchallenge"),
        ],
        [
            InlineKeyboardButton(
                "📋 All Routes (incl. Inactive)", callback_data="gui:cmd:routes_all"
            ),
            InlineKeyboardButton(
                "🎯 All Challenges (incl. Inactive)", callback_data="gui:cmd:challenges_all"
            ),
        ],
    ]


def _routesetter_menu_keyboard() -> InlineKeyboardMarkup:
    """GUI menu shown to Routesetters and Admins."""
    return InlineKeyboardMarkup(_routesetter_menu_rows())


def _admin_menu_rows() -> list[list[InlineKeyboardButton]]:
    """Inline button rows shown exclusively to Admins."""
    return [
        [
            InlineKeyboardButton("⏳ Pending", callback_data="gui:cmd:pending"),
            InlineKeyboardButton("📋 All Submissions", callback_data="gui:cmd:submissions"),
        ],
        [
            InlineKeyboardButton("🔎 View Submission", callback_data="gui:cmd:submission"),
            InlineKeyboardButton(
                "🪪 Profile Requests", callback_data="gui:cmd:profilerequests"
            ),
        ],
        [
            InlineKeyboardButton("➕/➖ Adjust Points", callback_data="gui:cmd:adjustpoints"),
            InlineKeyboardButton("🏖️ Holiday Mode", callback_data="gui:cmd:holidaymode"),
        ],
        [
            InlineKeyboardButton("🔧 Routesetters", callback_data="gui:cmd:routesetters"),
            InlineKeyboardButton("📜 Logs", callback_data="gui:cmd:logs"),
        ],
        [
            InlineKeyboardButton("📊 Export CSV", callback_data="gui:cmd:export"),
            InlineKeyboardButton("📢 Broadcast", callback_data="gui:cmd:broadcast"),
        ],
    ]


def _admin_menu_keyboard() -> InlineKeyboardMarkup:
    """GUI menu shown exclusively to Admins."""
    return InlineKeyboardMarkup(_admin_menu_rows())


def _get_allowed_menu_pages(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> list[tuple[str, str, str, list[list[InlineKeyboardButton]]]]:
    """Return ordered list of (key, tab_label, header_text, rows) pages the user is allowed to see."""
    pages: list[tuple[str, str, str, list[list[InlineKeyboardButton]]]] = []
    if _is_registered(update, context):
        pages.append(
            (
                "climber",
                "🧗 Climber",
                "🧗 Climber Menu — select an action below:",
                _climber_menu_rows(),
            )
        )
    else:
        pages.append(
            (
                "unregistered",
                "👤 Guest",
                "👤 Unregistered Menu — register to unlock climber features:",
                _unregistered_menu_rows(),
            )
        )
    if _can_manage_routes(update, context):
        pages.append(
            (
                "routesetter",
                "🔧 Routesetter",
                "🔧 Routesetter Menu — manage climbing routes & challenges:",
                _routesetter_menu_rows(),
            )
        )
    if _is_admin(update):
        pages.append(
            (
                "admin",
                "🛡️ Admin",
                "🛡️ Admin Menu — competition administration:",
                _admin_menu_rows(),
            )
        )
    return pages


def _build_menu_page(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    page: Optional[int] = None,
) -> tuple[str, InlineKeyboardMarkup, int]:
    """Build (header_text, InlineKeyboardMarkup, clamped_page) for a single paged role menu."""
    pages = _get_allowed_menu_pages(update, context)
    user_data = getattr(context, "user_data", None)
    if page is None:
        raw_page = user_data.get("menu_page", 0) if isinstance(user_data, dict) else 0
        page_idx = raw_page if isinstance(raw_page, int) else 0
    else:
        page_idx = int(page)
    page_idx = max(0, min(page_idx, len(pages) - 1))
    if isinstance(user_data, dict):
        user_data["menu_page"] = page_idx

    _key, _tab, header, base_rows = pages[page_idx]
    rows = [list(r) for r in base_rows]
    if len(pages) > 1:
        header = f"{header[:-1]} (Page {page_idx + 1}/{len(pages)}):"
        tab_row = [
            InlineKeyboardButton(
                f"• {tab} •" if i == page_idx else tab,
                callback_data=f"gui:menu:{i}",
            )
            for i, (_k, tab, _h, _r) in enumerate(pages)
        ]
        rows.append(tab_row)
    return header, InlineKeyboardMarkup(rows), page_idx


async def _send_role_menus(
    message: Any,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    page: Optional[int] = None,
    force_new: bool = False,
) -> None:
    """Render the user's single paged role-based GUI menu (editing in place on callbacks)."""
    header, markup, _idx = _build_menu_page(update, context, page=page)
    await _render_screen(
        update,
        context,
        header,
        reply_markup=markup,
        track=True,
        force_new=force_new,
    )


def _clear_conversation_data(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in _CONVERSATION_DATA_KEYS:
        context.user_data.pop(key, None)


def _extract_photo_info(message: Any) -> Optional[tuple[str, str]]:
    """Extracts (file_id, media_type) if message contains a photo/image, else None."""
    photos = getattr(message, "photo", None)
    if photos:
        return photos[-1].file_id, "photo"
    doc = getattr(message, "document", None)
    if doc and getattr(doc, "mime_type", None) and str(doc.mime_type).startswith("image/"):
        return doc.file_id, "document"
    return None


def _extract_video_info(message: Any) -> Optional[tuple[str, str]]:
    """Extracts (file_id, media_type) if message contains a video, else None."""
    if getattr(message, "video", None):
        return message.video.file_id, "video"
    if getattr(message, "video_note", None):
        return message.video_note.file_id, "video_note"
    if getattr(message, "animation", None):
        return message.animation.file_id, "animation"
    doc = getattr(message, "document", None)
    if doc and getattr(doc, "mime_type", None) and str(doc.mime_type).startswith("video/"):
        return doc.file_id, "document"
    return None


def _extract_command_and_args(
    text: str, bot_username: Optional[str]
) -> Optional[tuple[str, str]]:
    """Extracts (base_command, rest_of_text) if text starts with /cmd[@bot]."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    parts = stripped.split(maxsplit=1)
    cmd_token = parts[0][1:]
    rest = parts[1] if len(parts) > 1 else ""
    if "@" in cmd_token:
        cmd_name, target_bot = cmd_token.split("@", 1)
        if bot_username and target_bot.lower() != bot_username.lower():
            return None
    else:
        cmd_name = cmd_token
    return cmd_name.lower(), rest


def _non_text_prompt(
    prompt: str,
    next_state: int,
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[int]]:
    """Creates a ConversationHandler state callback that prompts for valid input and stays in state."""

    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        if update.effective_message:
            await _render_screen(
                update, context, prompt, reply_markup=reply_markup, track=True
            )
        return next_state

    return _handler
